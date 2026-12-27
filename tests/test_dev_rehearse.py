"""scripts/dev/rehearse.py reads a hardware-session checklist and tests what is deterministic in it.

`/hardware-session <stand> rehearse` walks a visit's checklist on the stand's rough demo; the
script reads the checklist and finds the lines that name what the tool at the commit lacks
(#1071). Checklists are inline strings, never a data file (FM-101); the tree the check reads
is a toy one, except in the one test that reads the real tree. The skill is read as a
document at the end of the module.
"""

import argparse
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "dev" / "rehearse.py"
SKILL = ROOT / ".claude" / "skills" / "hardware-session" / "SKILL.md"


def _load():
    spec = importlib.util.spec_from_file_location("rehearse_script", SCRIPT)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


rh = _load()

NS = SimpleNamespace
MICRO = "\N{MICRO SIGN}"
ELLIPSIS = "\N{HORIZONTAL ELLIPSIS}"
BALLOT_X = "\N{BALLOT X}"


# -- a toy tree: what the check reads is injected ------------------------------------


def flag(*names, secondary=()):
    return NS(opts=list(names), secondary_opts=list(secondary), is_flag=True)


def value(*names):
    return NS(opts=list(names), secondary_opts=[], is_flag=False)


def arg(name):
    return NS(opts=[name], secondary_opts=[], is_flag=None)


def leaf(*params):
    return NS(params=list(params))


def group(**commands):
    return NS(params=[], commands=commands)


PROFILE = value("--profile", "-p")
TOY = NS(
    params=[flag("--verbose", "-v"), flag("--debug")],
    commands={
        "doctor": leaf(PROFILE, value("--config", "-c")),
        "snap": leaf(
            value("--out"), value("--exposure-ms"), value("--channel"), PROFILE
        ),
        "run": leaf(
            arg("name"),
            flag("--list"),
            flag("--show-params"),
            value("--param"),
            value("--run-doc"),
            PROFILE,
        ),
        "ui": leaf(value("--run-doc"), flag("--dry-run"), PROFILE),
        "cache": leaf(flag("--cache", secondary=("--no-cache",))),
        "z": group(
            get=leaf(PROFILE),
            jog=leaf(arg("dz_um"), flag("--force"), PROFILE),
            move=leaf(arg("z_um"), PROFILE),
        ),
        "objective": group(set=leaf(arg("label"), flag("--confirm"), PROFILE)),
    },
)
PLUGINS = {"goto-well": frozenset({"well", "side", "plate"})}
SCREENS = ("plate", "focus", "marks", "choice", "going", "ended", "done")
# 12 keys, then `calibrate-scan` (the 12th) and `shift`, as `plate-to-nis` has them
STEPS = {
    "toy-nis": (*(f"s{i}" for i in range(1, 12)), "calibrate-scan", "shift"),
    "toy-timelapse": ("stand", "plate-on", "focus-eye", "marks"),
}


def run_check(text, *, plugin_calls=None):
    def plugin_params(name):
        if plugin_calls is not None:
            plugin_calls.append(name)
        if name not in PLUGINS:
            raise rh.NoPluginError(f"no plugin named '{name}'")
        return PLUGINS[name]

    return rh.check(
        text,
        cli=TOY,
        plugin_params=plugin_params,
        screens=SCREENS,
        recipe_steps=STEPS,
    )


def fence(*rows, lang="bat"):
    """A fenced block whose first row is line 2 of the checklist."""
    return "\n".join([f"```{lang}", *rows, "```", ""])


def statements(text, kind="cli"):
    return [line.text for line in rh.parse(text) if line.kind == kind]


# -- the reader (D5) -----------------------------------------------------------------


def test_a_fence_opened_on_a_list_item_line_is_a_fence() -> None:
    # Ti2-E session 10's note opens one as `  3. ```bat`: a reader that wants the
    # backticks alone on the line reads every bullet after it as a command.
    text = "\n".join(
        [
            "## 3.8 The end",
            "  2. In C1:",
            "     ```bat",
            "     smc run goto-well --run-doc a.json",
            "     ```",
            "  3. ```bat",
            "     smc run camera-calibration --run-doc b.json",
            "     ```",
            "     Then send its last lines. Never run it into the plate's record.",
            "  4. P: Ctrl-C, then go to 4.",
        ]
    )
    lines = rh.parse(text)
    assert [line.text for line in lines] == [
        "smc run goto-well --run-doc a.json",
        "smc run camera-calibration --run-doc b.json",
    ]
    assert [line.number for line in lines] == [4, 7]
    assert {line.source for line in lines} == {"fence"}


def test_an_inline_placeholder_is_not_a_command() -> None:
    # `smc ...` (session 10's line 74) and `smc run ...` (the Zeiss note's line 8) are
    # written in prose: no line, so no finding either.
    text = "\n".join(
        [
            f"Typed as `set SMC_PROFILE=x&& smc {ELLIPSIS}`: the profile is set first.",
            f"Every smc tool run (`smc run {ELLIPSIS}`) is a first at this stand.",
            "Then `smc ...` and `smc stage move <x> <y>`; and `smc` alone.",
        ]
    )
    assert rh.parse(text) == []
    assert run_check(text) == []


def test_a_chain_a_cmd_wrapper_and_a_redirection_give_each_smc_statement() -> None:
    assert statements(fence('smc z move 3720 && smc objective set "x" --confirm')) == [
        "smc z move 3720",
        'smc objective set "x" --confirm',
    ]
    wrapper = (
        'cmd /v:on /c "echo !time! & smc snap --channel GFP --out %S%\\g.tif & '
        'echo !time!"'
    )
    assert statements(fence(wrapper)) == ["smc snap --channel GFP --out %S%\\g.tif"]
    # the echo is plumbing, read from inside the wrapper, and the wrapper itself is not a line
    assert [line.kind for line in rh.parse(fence(wrapper))] == [
        "plumbing",
        "cli",
        "plumbing",
    ]
    # a redirection ends the statement, and the `&` of `2>&1` is a handle, not a separator
    lines = rh.parse(fence("smc -v ui --run-doc r.json > p.log 2>&1"))
    assert [(line.text, line.kind) for line in lines] == [
        ("smc -v ui --run-doc r.json", "cli")
    ]
    # `set X=Y&&` prefixes are statements of their own: the command starts at `smc`
    prefixed = fence("set SMC_PROFILE=p&&set PYTHONUTF8=1&& smc doctor")
    assert statements(prefixed) == ["smc doctor"]
    assert statements(prefixed, "plumbing") == [
        "set SMC_PROFILE=p",
        "set PYTHONUTF8=1",
    ]
    assert [line.id for line in rh.parse(prefixed)] == ["L2", "L2.2", "L2.3"]
    # an inline span takes the same prefix
    inline = rh.parse("Over SSH: `set PYTHONUTF8=1&& smc doctor -p x` once.")
    assert [(line.text, line.source) for line in inline] == [
        ("smc doctor -p x", "inline")
    ]


def test_a_pipe_inside_quotes_and_a_placeholder_value_in_a_fence_are_read_whole() -> (
    None
):
    text = fence(
        'powershell -NoProfile -c "Get-HotFix | Select-Object -Last 3"',
        "smc run camera-calibration --param search_well=<W1> --param a=1",
        "smc stage move <W1's centre x> <W1's centre y>",
        'smc run objective-shift --param "wells=[\\"B2\\"]" --param side=+X',
    )
    lines = rh.parse(text)
    assert [line.kind for line in lines] == ["pc", "cli", "cli", "cli"]
    assert lines[1].text.endswith(
        "--param a=1"
    )  # `<W1>` inside a value is not a redirection
    assert lines[2].text == "smc stage move"  # a token that starts with `<` is
    # `\"` inside quotes is one literal quote: the JSON of a `--param` is one token
    assert rh._tokens(lines[3].text)[3:] == [
        "--param",
        'wells=["B2"]',
        "--param",
        "side=+X",
    ]


def test_a_crlf_checklist_gives_the_same_lines_and_findings() -> None:
    # a note pasted through a Remote Desktop has CRLF (FM-101)
    text = "\n".join(
        [
            "## 1. State",
            "**1.1 Read.**",
            "```bat",
            "set W1=",
            "smc z get && smc objective set x",
            "smc z nudge 5 > out.log",
            "echo %W2%",
            "```",
            "The `fields` screen and `smc z get`.",
        ]
    )
    twin = text.replace("\n", "\r\n")
    assert rh.parse(twin) == rh.parse(text)
    assert [(f.number, f.problem) for f in run_check(twin)] == [
        (f.number, f.problem) for f in run_check(text)
    ]
    assert len(run_check(text)) == 3  # z nudge, %W2%, the `fields` screen


def test_a_line_knows_its_section_by_heading_or_bold_sub_step() -> None:
    text = "\n".join(
        [
            "## 3. The tool at `/`, two wells",
            "```bat",
            "smc doctor",
            "```",
            "**3.2 Focus by eye.**",
            "1. **Live**, then **Enlarge**: `smc z get`.",
            "**6a. A calibration on the larvae**",
            "```bat",
            "smc z get",
            "```",
            "## 4. The shift",
            "```bat",
            "smc autofocus get",
            "```",
        ]
    )
    assert [(line.text, line.section) for line in rh.parse(text)] == [
        ("smc doctor", "3. The tool at `/`, two wells"),
        (
            "smc z get",
            "3.2 Focus by eye.",
        ),  # a bold label overrides the heading above it
        ("smc z get", "6a. A calibration on the larvae"),
        ("smc autofocus get", "4. The shift"),  # and a heading overrides the label
    ]


@pytest.mark.parametrize(
    ("word", "kind"),
    [
        ("smc", "cli"),
        ("python", "python"),
        ("cd", "plumbing"),
        ("mkdir", "plumbing"),
        ("type", "plumbing"),
        ("tasklist", "pc"),
        ("git", "pc"),
        ("ver", "pc"),
        ("Get-Service", "pc"),
        ("Stop-Service", "pc"),
        ("[System.IO.Directory]::GetFiles('x')", "pc"),
        ("frobnicate", "unknown"),
        (".venv\\Scripts\\activate", "unknown"),
    ],
)
def test_each_first_word_is_one_kind(word: str, kind: str) -> None:
    assert rh.classify(word) == kind


@pytest.mark.parametrize("language", ["text", "json", "xml", "diff", "log"])
def test_a_fence_in_another_language_is_output_not_commands(language: str) -> None:
    text = fence("smc z get", "ver", lang=language)
    assert rh.parse(text) == []
    # an unlabeled fence is read as commands, and so is one in a shell's language
    assert statements(fence("smc z get", lang="")) == ["smc z get"]
    assert statements(fence("smc z get", lang="powershell")) == ["smc z get"]


# -- the resolver (D6) ----------------------------------------------------------------


def test_a_command_the_cli_lacks_is_a_finding_that_names_it() -> None:
    findings = run_check(fence("smc z get", "smc z nudge 5", "smc frobnicate"))
    assert [(f.number, f.text) for f in findings] == [
        (3, "smc z nudge 5"),
        (4, "smc frobnicate"),
    ]
    assert "no command 'z nudge'" in findings[0].problem
    assert "no command 'frobnicate'" in findings[1].problem


def test_an_option_the_command_lacks_is_a_finding() -> None:
    findings = run_check(fence("smc z jog 5 --floorr", "smc z jog 5 --force"))
    assert [f.number for f in findings] == [2]
    assert "--floorr" in findings[0].problem
    # a `--x/--no-x` flag is accepted by either name, and a short option by its own
    assert run_check(fence("smc cache --cache", "smc cache --no-cache")) == []
    assert run_check(fence("smc doctor -p demo", "smc doctor --profile=demo")) == []


def test_a_global_option_the_root_does_not_take_is_one_finding() -> None:
    # Ti2-E session 6: `smc -p nikon-ti2 doctor` was refused at the stand. The rest of the
    # statement is not read: one finding, not one for the profile and one for the command.
    findings = run_check(fence("smc -p nikon-ti2 nosuchcommand --nosuchoption"))
    assert len(findings) == 1
    assert "'-p'" in findings[0].problem
    assert "each command" in findings[0].problem
    assert run_check(fence("smc -v doctor -p nikon-ti2", "smc --debug -v ui")) == []


def test_a_negative_number_and_an_options_value_are_not_options() -> None:
    text = fence(
        "set S=out",
        "smc z jog -20",
        "smc snap --exposure-ms 20 --out %S%\\a.tif",
        "smc snap --out -odd-name.tif",
        "smc run goto-well --param side=-X",
        "smc run goto-well --param side=-X --param well=B2",
    )
    assert run_check(text) == []


def test_a_plugin_that_does_not_load_and_a_param_it_lacks_are_findings() -> None:
    text = fence(
        "smc run goto-wall",
        "smc run goto-well --param wel=B2",
        "smc run goto-well --param well=B2 --param side=+X",
        "smc run goto-well --param oops",
    )
    findings = run_check(text)
    assert [f.number for f in findings] == [2, 3, 5]
    assert "no plugin 'goto-wall'" in findings[0].problem
    assert "'wel'" in findings[1].problem
    assert "well" in findings[1].problem  # what the plugin takes is named
    assert "key=value" in findings[2].problem


def test_list_and_show_params_need_no_plugin_name() -> None:
    calls: list[str] = []
    findings = run_check(
        fence("smc run --list", "smc run --show-params", "smc run"),
        plugin_calls=calls,
    )
    assert findings == []
    assert calls == []


def test_a_screen_the_tool_lacks_is_a_finding() -> None:
    text = "\n".join(
        [
            "Tap the well on the `fields` screen.",  # the tool has no such screen
            "On the `choice` screen the operator looks at each well.",
            "The screen `choice` asks to save the list.",
            "The touch screen (screen) reads Z in mm.",
            "The screen `nosuch` is not there either.",
        ]
    )
    findings = run_check(text)
    assert [(f.number, f.text) for f in findings] == [
        (1, "`fields` screen"),
        (5, "screen `nosuch`"),
    ]
    assert "choice" in findings[0].problem  # the screens it has are named


def test_a_step_number_and_key_that_disagree_are_a_finding() -> None:
    text = "\n".join(
        [
            "step 12 (`calibrate-scan`, first time at the stand)",  # right
            "step 13 (`calibrate-scan`)",  # it is step 12
            "step 99 (`nope`)",  # no recipe has it
            "step 4 (`marks`) and step 3 (`focus-eye`)",  # right in the second recipe
            "step 2 (`marks`)",  # the second recipe has it at 4
            "step 2 (`unknown-key`)",  # step 2 exists, the key does not
        ]
    )
    findings = run_check(text)
    assert [f.number for f in findings] == [2, 3, 5, 6]
    assert "step 12 of toy-nis" in findings[0].problem
    assert "no recipe has a step 99" in findings[1].problem
    assert "step 4 of toy-timelapse" in findings[2].problem
    assert "no recipe has a step 'unknown-key'" in findings[3].problem


def test_a_variable_used_before_it_is_set_is_a_finding_and_a_builtin_is_not() -> None:
    text = "\n".join(
        [
            "The value %X% in prose is not read.",
            "```bat",
            "smc run goto-well --param well=%W1%",  # line 3: not set yet
            "set W1=",  # blank counts as set
            "smc run goto-well --param well=%W1%",  # line 5: set above
            "set w4=1",
            "echo %W4% %USERPROFILE% %TIME% %ERRORLEVEL% !time!",
            "set W2=B2&& smc run goto-well --param well=%W2%",  # cmd expands %W2% first
            "echo %W2%",  # but it is set by now
            "```",
        ]
    )
    findings = run_check(text)
    assert [(f.number, f.text) for f in findings] == [
        (3, "smc run goto-well --param well=%W1%"),
        (8, "smc run goto-well --param well=%W2%"),
    ]
    assert "%W1%" in findings[0].problem
    assert "set W1=" in findings[0].problem


def test_every_finding_is_reported_not_the_first() -> None:
    # FM-98: a finding never ends the check
    findings = run_check(fence("smc z nudge 5", "smc z get --nope", "echo %UNSET%"))
    assert [f.number for f in findings] == [2, 3, 4]


def test_the_real_tree_takes_the_lines_the_notes_use_and_refuses_one_that_is_not_there() -> (
    None
):
    clean = fence(
        "smc z get",
        'smc objective set "x" --confirm',
        "smc run goto-well --run-doc a.json --param well=B2",
        "smc -v ui --run-doc a.json",
        "smc doctor -p demo-sample-rough",
    )
    assert rh.check_real(clean) == []
    bad = rh.check_real(fence("smc z nudge 5", "smc run goto-well --param wel=B2"))
    assert [f.number for f in bad] == [2, 3]
    assert "no command 'z nudge'" in bad[0].problem
    assert "'wel'" in bad[1].problem
    # a plugin that is not registered is a finding, not an exception
    assert "no plugin" in rh.check_real(fence("smc run no-such-plugin"))[0].problem

    # the screens and the steps are the tool's own, read here from the tool's types and not
    # from the function under test (a `recipe_steps()` that dropped a step, reversed them or
    # added a screen was green when the expectation came from the same function)
    import typing

    from smc.recipes import RECIPES
    from smc.ui.tool import ToolScreen

    assert rh.recipe_steps() == {
        recipe.name: tuple(step.key for step in recipe.steps) for recipe in RECIPES
    }
    nis = next(r for r in RECIPES if r.name == "plate-to-nis")
    n = [step.key for step in nis.steps].index("calibrate-scan") + 1
    assert rh.check_real(f"step {n} (`calibrate-scan`, first time).") == []
    wrong = rh.check_real(f"step {n + 1} (`calibrate-scan`)")
    assert [f.number for f in wrong] == [1]
    assert f"step {n} of plate-to-nis" in wrong[0].problem

    screens = typing.get_args(ToolScreen)
    assert rh.tool_screens() == screens
    for screen in screens:
        assert rh.check_real(f"The `{screen}` screen asks.") == [], screen
    absent = rh.check_real("The `fields` screen asks.")
    assert [f.number for f in absent] == [1]
    assert "fields" not in screens


# -- the rough stand (D7) and the note (D2) -----------------------------------------


def test_the_rough_stand_of_a_microscope_is_the_profile_whose_rough_table_names_it(
    tmp_path: Path,
) -> None:
    assert rh.rough_stand("nikon-ti2", ROOT / "profiles") == "demo-sample-rough"
    assert rh.rough_stand("nikon-tie", ROOT / "profiles") is None
    # the same profile with its [rough] table cut out is not a rough stand
    kept: list[str] = []
    in_rough = False
    source = (ROOT / "profiles" / "demo-sample-rough.toml").read_text(encoding="utf-8")
    for row in source.splitlines():
        if row.startswith("["):
            in_rough = row.strip() == "[rough]"
        if not in_rough:
            kept.append(row)
    assert len(kept) < len(source.splitlines())
    (tmp_path / "demo-sample-rough.toml").write_text(
        "\n".join(kept) + "\n", encoding="utf-8"
    )
    assert rh.rough_stand("nikon-ti2", tmp_path) is None


def test_a_microscope_with_no_rough_stand_gets_exit_3_and_a_line_saying_so(
    capsys: pytest.CaptureFixture[str],
) -> None:
    # `nikon-tie` never has one; the Zeiss's answer changes when its stand lands (#1069)
    assert rh.main(["rough", "nikon-tie"]) == 3
    assert "no rough stand for nikon-tie" in capsys.readouterr().out
    assert rh.main(["rough", "nikon-ti2"]) == 0
    assert capsys.readouterr().out.strip() == "demo-sample-rough"
    assert rh.main(["rough", "zeiss-observer7"]) == 0
    assert capsys.readouterr().out.strip() == "demo-zeiss-rough"


@pytest.mark.parametrize(
    "before",
    [
        "call",
        "CALL",
        "@call",
        "call call",
        "if exist r.json",
        "IF NOT EXIST r.json",
        "if not defined S",
        "if errorlevel 1",
        "if cmdextversion 2",
        "if /i not errorlevel 0",
        'if "a"=="b"',
        "if a==b",
        "if a == b",
        "if a== b",
        "if a ==b",
        "if /i a equ b",
        "if a neq b",
        "if 1 lss 2",
        "if 1 leq 2",
        "if 1 gtr 2",
        "if not 1 GEQ 2",
        "if exist r.json call",
        "call if exist r.json",
        "if exist r.json if a==b",
    ],
)
def test_a_call_or_an_if_before_smc_is_checked_as_the_smc_line_it_runs(
    before: str,
) -> None:
    # A wrong command behind each form is one finding: the statement is smc's, and before
    # this it read `unknown`, so a checklist that was wrong there read clean.
    right = fence(f"{before} smc z jog 1")
    wrong = fence(f"{before} smc z nudge 5")
    assert statements(right) == [f"{before} smc z jog 1"]
    assert run_check(right) == []
    assert [f.problem for f in run_check(wrong)] == ["no command 'z nudge'"]


def test_an_if_runs_only_what_follows_its_condition() -> None:
    # `echo smc` is echo's, a block's `(` and `)` are cmd's and not the command's, an
    # unreadable condition is left as it is, and the condition's own `%X%` is still read.
    assert run_check(fence("if exist x echo smc z nudge 5")) == []
    assert statements(fence("if exist x echo smc z nudge 5")) == []
    blocked = fence("if exist x (smc z jog 1) ", 'if a==b ("smc" z nudge 5)')
    assert statements(blocked) == [
        "if exist x (smc z jog 1)",
        'if a==b ("smc" z nudge 5)',
    ]
    assert [f.problem for f in run_check(blocked)] == ["no command 'z nudge'"]
    assert run_check(fence("if x smc z nudge 5", "if exist", "call", "if a==b")) == []
    unset = run_check(fence("if %X%==1 smc z get"))
    assert [f.problem.startswith("%X% is used") for f in unset] == [True]


def test_a_blocks_parentheses_are_cut_outside_quotes_and_what_is_inside_is_read_on() -> (
    None
):
    # A quoted `)` is the value's, not the block's: the `--param` after it is still checked.
    quoted = 'if exist x (smc run goto-well --param "well=a)b" --param wel=up)'
    assert ["no param 'wel'" in f.problem for f in run_check(fence(quoted))] == [True]
    # What follows the block's `)` (an `else`) is not the command's: its option is not the command's.
    assert (
        run_check(fence("if exist r.json (smc z get) else (git log --oneline)")) == []
    )
    # A `call` inside a block is read on.
    inside = fence("if exist x (call smc z nudge 5)")
    assert [f.problem for f in run_check(inside)] == ["no command 'z nudge'"]


@pytest.mark.parametrize(
    ("line", "names"),
    [
        (r"smc z get>%S%\d.txt", ["%S%"]),
        (r"smc z get > %S%\d.txt 2>&1", ["%S%"]),
        (r"if exist r.json smc z get>>%S%\d.txt", ["%S%"]),
        (r"smc z get<%IN%", ["%IN%"]),
    ],
)
def test_a_variable_in_the_file_a_redirection_names_is_still_read(
    line: str, names: list[str]
) -> None:
    # cmd expands `%NAME%` when it reads the line, the redirection's file included: cutting the
    # redirection from the statement must not cut the check with it.
    found = run_check(fence(line))
    assert [f.problem.split()[0] for f in found] == names
    assert found[0].text == line
    assert run_check(fence("set S=C:\\out", "set IN=x", line)) == []


@pytest.mark.parametrize(
    ("line", "read"),
    [
        ("smc doctor>log.txt", "smc doctor"),
        ("smc doctor>>log.txt", "smc doctor"),
        ("smc doctor<in.txt", "smc doctor"),
        ("smc doctor<in.txt >out.txt", "smc doctor"),
        ("smc doctor>log 2>&1", "smc doctor"),
        ("smc doctor2>log", "smc doctor2"),
        ("smc doctor 2>log", "smc doctor"),
        ("smc run goto-well --param well=<W1>", "smc run goto-well --param well=<W1>"),
        (
            "smc run goto-well --param well=<the well> --param side=up>log",
            "smc run goto-well --param well=<the well> --param side=up",
        ),
        ("smc run goto-well --param well=^>x", "smc run goto-well --param well=^>x"),
        (
            'smc run goto-well --param "well=a>b"',
            'smc run goto-well --param "well=a>b"',
        ),
        ("smc run goto-well --param well=^^>log", "smc run goto-well --param well=^^"),
    ],
)
def test_a_glued_redirection_ends_a_statement_and_a_placeholder_does_not(
    line: str, read: str
) -> None:
    assert [ln.text for ln in rh.parse(fence(line))] == [read]


@pytest.mark.parametrize(
    ("line", "read"),
    [
        ("smc doctor a->b --bogus", "smc doctor a- --bogus"),
        ("smc doctor >log.txt --bogus", "smc doctor --bogus"),
        ("smc doctor > log.txt --bogus", "smc doctor --bogus"),
        (r'smc doctor > "C:\my logs\d.txt" --bogus', "smc doctor --bogus"),
        ("smc doctor 2>&1 >>d.txt --bogus", "smc doctor --bogus"),
        ("smc doctor <in.txt >out.txt --bogus", "smc doctor --bogus"),
        ("smc doctor>a^>b --bogus", "smc doctor --bogus"),
        (r"smc doctor > <folder>\d.txt --bogus", "smc doctor --bogus"),
        (">log.txt smc doctor --bogus", "smc doctor --bogus"),
    ],
)
def test_a_redirection_takes_its_file_and_what_follows_is_still_checked(
    line: str, read: str
) -> None:
    # cmd takes the redirection out and passes the rest to smc: what follows it is checked
    assert [ln.text for ln in rh.parse(fence(line))] == [read]
    (finding,) = run_check(fence(line))
    assert "--bogus" in finding.problem


@pytest.mark.parametrize(
    "prompt",
    [
        "C:\\smc>",
        "c:\\>",
        "PS C:\\Users\\smc> ",
        "(venv) C:\\smc>",
        "(.venv) PS D:\\my data\\x> ",
    ],
)
def test_a_prompt_before_a_command_is_not_part_of_it(prompt: str) -> None:
    text = fence(f"{prompt}smc z nudge 5")
    assert statements(text) == ["smc z nudge 5"]
    assert [f.problem for f in run_check(text)] == ["no command 'z nudge'"]
    inline = rh.parse(f"Type `{prompt}smc z nudge 5` there.")
    assert [(ln.text, ln.source) for ln in inline] == [("smc z nudge 5", "inline")]
    # the prompt alone, as a console shows it before a command is typed, is no line
    assert rh.parse(fence(prompt.strip())) == []


@pytest.mark.parametrize(
    ("line", "read"),
    [
        (r"C:\tools\x.exe>log.txt", r"C:\tools\x.exe"),
        (r"C:\tools\X.BAT>log.txt", r"C:\tools\X.BAT"),
        (r"C:\tools\x.cmd --a>log.txt", r"C:\tools\x.cmd --a"),
        # a program called by its full path with no extension, its output to a file
        (
            r"C:\smc\.venv\Scripts\smc z get>log.txt",
            r"C:\smc\.venv\Scripts\smc z get",
        ),
        (
            r"C:\smc\.venv\Scripts\smc doctor>nul 2>&1",
            r"C:\smc\.venv\Scripts\smc doctor",
        ),
        (
            r'C:\smc\.venv\Scripts\smc doctor>"C:\my logs\d.json"',
            r"C:\smc\.venv\Scripts\smc doctor",
        ),
        (
            r"C:\smc\.venv\Scripts\smc doctor>>d.csv",
            r"C:\smc\.venv\Scripts\smc doctor",
        ),
        # a prompt's `>` has no blank before it: this one is a redirection
        (
            r"C:\smc\.venv\Scripts\smc z nudge 5 > out.dat",
            r"C:\smc\.venv\Scripts\smc z nudge 5",
        ),
        (r'C:\"my tools"\smc doctor>out.dat', r'C:\"my tools"\smc doctor'),
    ],
)
def test_a_programs_own_path_before_a_redirection_is_not_a_prompt(
    line: str, read: str
) -> None:
    assert [ln.text for ln in rh.parse(fence(line))] == [read]


def test_a_path_with_an_ampersand_is_no_prompt_and_a_prompt_may_redirect() -> None:
    chain = r"C:\smc\.venv\Scripts\activate && smc doctor>out.dat"
    assert [ln.text for ln in rh.parse(fence(chain))] == [
        r"C:\smc\.venv\Scripts\activate",
        "smc doctor",
    ]
    assert statements(fence(r"C:\smc>smc z get>log.txt")) == ["smc z get"]


@pytest.mark.parametrize(
    "line",
    [
        "if exist x (smc doctor >log.txt) else (ping -n 5 127.0.0.1 >nul)",
        "if errorlevel 1 (smc doctor>log.txt) else echo ok -n",
    ],
)
def test_a_blocks_closing_parenthesis_is_not_part_of_a_redirections_file(
    line: str,
) -> None:
    # the else branch would be read as arguments of the smc line before it
    assert run_check(fence(line)) == []


def test_a_parenthesis_inside_a_redirections_file_is_the_files_own() -> None:
    text = fence("smc doctor > run(2).log --bogus")
    assert [ln.text for ln in rh.parse(text)] == ["smc doctor --bogus"]


@pytest.mark.parametrize("word", ["rem", "REM", "@rem", "::"])
def test_a_comment_line_has_no_variable_finding(word: str) -> None:
    assert run_check(fence(f"{word} writes > %S%\\x")) == []
    assert run_check(fence(f"{word} %UNSET% is not passed to a program")) == []
    assert [f.number for f in run_check(fence("echo %UNSET%"))] == [2]


def comment(created_at, body, number=1):
    return {
        "created_at": created_at,
        "body": body,
        "html_url": f"https://github.com/o/r/issues/198#issuecomment-{number}",
    }


def test_the_newest_prep_note_is_the_checklist_by_its_date() -> None:
    older = comment("2026-12-08T10:00:00Z", "## Note (hardware session prep, 12-08)", 1)
    newer = comment("2026-12-14T17:38:55Z", "## Note (hardware session prep, 12-14)", 2)
    write_up = comment("2026-12-16T09:00:00Z", "## Note (hardware session write-up)", 3)
    design = comment("2026-12-15T09:00:00Z", "## Note (design session, 12-15)", 4)
    # in the wrong order, with a write-up and a design note newer than both
    assert rh.newest_checklist([newer, write_up, older, design]) is newer
    assert rh.newest_checklist([older, design, newer, write_up]) is newer
    assert rh.newest_checklist([write_up, design]) is None
    assert rh.newest_checklist([]) is None
    # a byte-order mark or a blank line before the header does not hide a note
    bom = comment(
        "2026-12-20T09:00:00Z", "\N{ZERO WIDTH NO-BREAK SPACE}\n" + newer["body"]
    )
    assert rh.newest_checklist([newer, bom]) is bom


class GhStub:
    """``gh_json`` that refuses a call that cannot work (FM-258) and serves one issue's comments."""

    def __init__(self, comments_by_issue) -> None:
        self.comments_by_issue = comments_by_issue
        self.asked: list[int] = []

    def __call__(self, *args):
        # the whole argv, as `gh` would get it: a part is not the whole (FM-256), and
        # `{owner}/{repo}` are the placeholders gh fills from the repository of its cwd,
        # so another owner or repository written out is a call that reads the wrong one
        assert args[:2] == ("api", "--paginate"), args
        assert len(args) == 3, args
        found = re.fullmatch(
            r"repos/\{owner\}/\{repo\}/issues/(\d+)/comments\?per_page=100", args[2]
        )
        assert found, args
        self.asked.append(int(found[1]))
        return self.comments_by_issue[int(found[1])]


def test_fetch_reads_every_page_and_takes_the_issue_from_the_stand_unless_given(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    ti2 = comment(
        "2026-12-14T17:38:55Z", "## Note (hardware session prep): Ti2-E " + MICRO, 1
    )
    zeiss = comment("2026-12-14T15:31:35Z", "## Note (hardware session prep): Zeiss", 2)
    stub = GhStub({198: [ti2], 27: [zeiss]})
    assert rh.fetch("nikon-ti2", stub) is ti2
    assert rh.fetch("zeiss-observer7", stub) is zeiss  # by name: the table's two rows
    assert rh.fetch(27, stub) is zeiss
    assert rh.fetch(198, stub) is ti2
    assert stub.asked == [198, 27, 27, 198]  # two different values: not one default
    with pytest.raises(ValueError, match="--issue"):
        rh.fetch("nikon-tie", stub)
    stub.asked.clear()

    # the command line: the stand's issue, unless `--issue` says another
    point = rh._load_script("smc_dev_point", rh.HERE / "point.py")
    monkeypatch.setattr(point, "gh_json", stub)
    out = tmp_path / "note.md"
    assert rh.main(["fetch", "nikon-ti2", "--out", str(out)]) == 0
    assert out.read_text(encoding="utf-8") == ti2["body"]
    assert "issuecomment-1" in capsys.readouterr().err
    assert rh.main(["fetch", "nikon-ti2", "--issue", "27", "--out", str(out)]) == 0
    assert out.read_text(encoding="utf-8") == zeiss["body"]
    assert stub.asked == [198, 27]
    # a stand with no prep note on its issue is exit 1, not an empty file
    quiet = GhStub({198: [comment("2026-12-14T17:00:00Z", "## Note (design session)")]})
    monkeypatch.setattr(point, "gh_json", quiet)
    assert rh.main(["fetch", "nikon-ti2", "--out", str(tmp_path / "none.md")]) == 1
    assert not (tmp_path / "none.md").exists()
    # and a stand it does not know, with no `--issue`, is a bad call
    assert rh.main(["fetch", "nikon-tie"]) == 2


def test_fetch_out_writes_the_note_byte_for_byte_and_stdout_gets_its_utf_8(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsysbinary: pytest.CaptureFixture[bytes],
) -> None:
    # a note edited in the web editor comes back with CRLF; text mode on Windows would
    # write each \n as \r\n and the ids of the lines would count every break twice (FM-101)
    body = "## Note (hardware session prep): a\r\nstep " + MICRO + "\r\n"
    point = rh._load_script("smc_dev_point", rh.HERE / "point.py")
    monkeypatch.setattr(point, "gh_json", GhStub({198: [comment("2026-12-14Z", body)]}))
    out = tmp_path / "note.md"
    assert rh.main(["fetch", "nikon-ti2", "--out", str(out)]) == 0
    assert out.read_bytes() == body.encode("utf-8")
    capsysbinary.readouterr()
    assert rh.main(["fetch", "nikon-ti2"]) == 0
    assert capsysbinary.readouterr().out == body.encode("utf-8")


def test_a_broken_profile_does_not_end_the_search_and_the_answer_is_the_files_name(
    tmp_path: Path,
) -> None:
    # SMC_PROFILE resolves `<name>.toml`: the answer is the file's stem, and it is not
    # `microscope.name` (here `demo-sample-rough`, in a file of another name)
    shutil.copy(ROOT / "profiles" / "demo-sample-rough.toml", tmp_path / "z-copy.toml")
    (tmp_path / "a-broken.toml").write_text("not [toml\n", encoding="utf-8")
    assert rh.rough_stand("nikon-ti2", tmp_path) == "z-copy"
    assert (
        rh.main(["check", str(tmp_path)]) == 2
    )  # a folder is a bad call, not a traceback


def test_a_file_that_is_not_utf_8_is_a_bad_call_not_a_finding(tmp_path: Path) -> None:
    # a note saved as "ANSI" holds 0xB5 for the micro sign: exit 1 means a finding
    path = tmp_path / "ansi.md"
    path.write_bytes(b"smc z get \xb5\n")
    assert rh.main(["lines", str(path)]) == 2
    assert rh.main(["check", str(path)]) == 2


# -- the tables that decide what a word is: each row pinned by a literal ----------------


@pytest.mark.parametrize(
    "word",
    [
        *("set", "cd", "title", "chcp", "mkdir", "md", "copy", "move", "del", "type"),
        *("dir", "if", "echo", "rem", "cls", "pause", "call", "ECHO", "@echo", "::"),
        "# a comment",
    ],
)
def test_every_plumbing_word_is_plumbing(word: str) -> None:
    assert rh.classify(word) == "plumbing"


@pytest.mark.parametrize(
    "word",
    [
        *("ver", "tasklist", "taskkill", "findstr", "git", "pip", "certutil", "dotnet"),
        *("powershell", "pwsh", "ssh", "scp", "ipconfig", "ping", "netstat", "wmic"),
        *("systeminfo", "reg", "sc", "net", "start", "where", "hostname", "whoami"),
        *("icacls", "robocopy", "xcopy", "GIT"),
    ],
)
def test_every_pc_word_is_a_pc_word(word: str) -> None:
    assert rh.classify(word) == "pc"


@pytest.mark.parametrize("word", ["smc", "smc.exe", "SMC"])
def test_smc_in_any_spelling_is_cli(word: str) -> None:
    assert rh.classify(word) == "cli"
    assert rh.classify("python3") == rh.classify("python.exe") == "python"


@pytest.mark.parametrize(
    "name",
    [
        *("USERPROFILE", "PROGRAMDATA", "PROGRAMFILES", "APPDATA", "LOCALAPPDATA"),
        *("TEMP", "TMP", "SYSTEMROOT", "SYSTEMDRIVE", "HOMEDRIVE", "HOMEPATH"),
        *("USERNAME", "COMPUTERNAME", "PATH", "CD", "DATE", "TIME", "ERRORLEVEL"),
        *("RANDOM", "WINDIR", "COMSPEC", "ALLUSERSPROFILE", "USERDOMAIN", "OS"),
        *("PUBLIC", "PROCESSOR_ARCHITECTURE", "PATHEXT", "PROGRAMW6432"),
        *("COMMONPROGRAMFILES", "ONEDRIVE", "ONEDRIVECOMMERCIAL", "ONEDRIVECONSUMER"),
    ],
)
def test_every_variable_cmd_sets_itself_is_not_a_finding(name: str) -> None:
    assert run_check(fence(f"echo %{name}%", f"echo %{name.lower()}%")) == []


@pytest.mark.parametrize(
    "language",
    [
        *("bat", "batch", "cmd", "powershell", "pwsh", "ps1"),
        *("sh", "bash", "console", "shell", "BAT"),
    ],
)
def test_a_fence_in_each_shell_language_is_read_as_commands(language: str) -> None:
    findings = run_check(fence("smc z nudge 5", lang=language))
    assert [f.number for f in findings] == [2]


# -- shapes of a real checklist that the first tests did not name ------------------------


def test_a_fence_closes_on_its_own_marker_and_a_sentence_that_starts_with_ticks_is_not_one() -> (
    None
):
    text = "\n".join(
        [
            "- ```PowerShell",
            "  smc z nudge 1",
            "  ```",
            "~~~bat",
            "smc z nudge 2",
            "```",  # a different marker: it does not close the tilde fence
            "smc z nudge 3",
            "~~~",
            "```inline``` code at the start of a sentence",  # not a fence
            "smc z nudge 4 is prose",
            "````bat",
            "smc z nudge 5",
            "```",  # shorter than the opening: it does not close it
            "smc z nudge 6",
            "````",
            "smc z nudge 7 is prose too",
        ]
    )
    assert statements(text) == [f"smc z nudge {n}" for n in (1, 2, 3, 5, 6)]


def test_an_option_written_with_an_equals_sign_or_attached_or_after_a_double_dash() -> (
    None
):
    found = run_check(fence("smc run goto-well --param=wel=B2"))
    assert [f.number for f in found] == [2]
    assert "'wel'" in found[0].problem
    clean = fence(
        "smc run goto-well --param=well=B2",
        "smc doctor -pdemo",
        "smc doctor --help",
        "smc z --help",
        "smc run goto-well -- --not-an-option",
        'smc snap --out "a -b.tif" --channel BF',
    )
    assert run_check(clean) == []


def test_a_pipe_outside_quotes_and_an_escaped_ampersand_split_or_do_not() -> None:
    assert statements(fence("echo y | smc z get")) == ["smc z get"]
    assert statements(fence("echo a ^& smc z nudge 5")) == []  # `^&` is a literal `&`
    assert (
        statements(fence('echo "a | smc z nudge 5"')) == []
    )  # a pipe in quotes is not


def test_a_cmd_line_that_ends_in_a_caret_goes_on_in_the_next_line() -> None:
    text = fence(
        "smc run goto-well ^",
        "    --run-doc a.json ^",
        "    --param wel=B2",
        "smc z get",
        "smc z nudge 9 ^",  # an unfinished line at the end of the fence is still read
    )
    lines = [line for line in rh.parse(text) if line.kind == "cli"]
    assert [(line.number, line.text) for line in lines] == [
        (2, "smc run goto-well --run-doc a.json --param wel=B2"),
        (5, "smc z get"),
        (6, "smc z nudge 9"),
    ]
    assert [f.number for f in run_check(text)] == [2, 6]


def test_a_variable_set_in_prose_or_in_any_case_is_set_and_a_repeated_one_is_one_finding() -> (
    None
):
    text = "\n".join(
        [
            "In C1 type `set W1=B2`, and the guide sends the rest.",
            "```bat",
            "smc run goto-well --param well=%W1%",
            "SET W3=",
            "set /a N=1",
            "set /p ANSWER=Which?",
            "echo %w3% %N% %answer%",
            "echo %UNSET% %UNSET% %unset%",
            "```",
        ]
    )
    findings = run_check(text)
    assert [(f.number, f.text) for f in findings] == [
        (8, "echo %UNSET% %UNSET% %unset%")
    ]


def test_a_checklist_that_read_nothing_or_skipped_a_fence_says_so(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # a fence in a language that is not a shell's is output (D5), and a checklist whose
    # commands are all in one would read clean: the line says what was not read (FM-98)
    path = tmp_path / "yaml.md"
    path.write_text(fence("smc z nudge 5", lang="yaml"), encoding="utf-8")
    assert rh.main(["check", str(path)]) == 0
    said = capsys.readouterr().out
    assert "0 statements read" in said
    assert "fences read as output: yaml x1" in said
    assert "nothing was read" in said
    assert rh.main(["lines", str(path)]) == 0
    assert json.loads(capsys.readouterr().out)["fences_read_as_output"] == {"yaml": 1}
    mixed = tmp_path / "mixed.md"
    mixed.write_text(
        fence("smc z get") + fence("x", lang="text") + fence("y", lang="text"),
        encoding="utf-8",
    )
    assert rh.main(["check", str(mixed)]) == 0
    said = capsys.readouterr().out
    assert "1 statements read" in said
    assert "text x2" in said
    assert "nothing was read" not in said


# -- the command line under a console that is not UTF-8 (FM-20, FM-42) -----------------


def run_cli(tmp_path: Path, checklist: str, *argv: str):
    """The script as a subprocess under cp1252, its stdout in a file (read as bytes)."""
    source = tmp_path / "checklist.md"
    source.write_text(checklist, encoding="utf-8")
    out = tmp_path / "stdout.txt"
    env = {**os.environ, "PYTHONIOENCODING": "cp1252", "PYTHONUTF8": "0"}
    with out.open("wb") as sink:
        proc = subprocess.run(
            [sys.executable, str(SCRIPT), *argv, str(source)],
            stdout=sink,
            stderr=subprocess.PIPE,
            env=env,
            check=False,
            timeout=120,
        )
    return proc.returncode, out.read_bytes(), proc.stderr


def test_check_prints_ascii_and_exits_1_on_a_finding_under_cp1252(
    tmp_path: Path,
) -> None:
    prose = f"Step {MICRO}m {ELLIPSIS} {BALLOT_X}"
    clean = f"## 1. {prose}\n{fence('smc z get')}"
    code, stdout, stderr = run_cli(tmp_path, clean, "check")
    assert code == 0, stderr
    assert stdout.decode("ascii").startswith("ok:")

    dirty = f"## 1. {prose}\n{fence('smc z nudge 5 ' + BALLOT_X)}"
    code, stdout, stderr = run_cli(tmp_path, dirty, "check")
    assert code == 1, stderr
    shown = stdout.decode("ascii")  # every byte is ASCII, or this raises
    assert "no command 'z nudge'" in shown
    assert "\\u2717" in shown  # what cp1252 cannot print is escaped, not an error
    assert b"Traceback" not in stderr

    # a file that is not there is a bad call (exit 2), not a traceback
    missing = subprocess.run(
        [sys.executable, str(SCRIPT), "check", str(tmp_path / "no-such-file.md")],
        capture_output=True,
        check=False,
        timeout=120,
    )
    assert missing.returncode == 2


def test_lines_is_json_and_counts_each_kind(tmp_path: Path) -> None:
    checklist = (
        f"## 1. {MICRO} {ELLIPSIS}\n"
        + fence("cd C:\\x", "smc z get", "ver", "frobnicate now")
        + "Then `smc doctor`.\n"
    )
    code, stdout, stderr = run_cli(tmp_path, checklist, "lines")
    assert code == 0, stderr
    document = json.loads(stdout.decode("ascii"))
    assert document["count"] == 5
    assert document["kinds"] == {"plumbing": 1, "cli": 2, "pc": 1, "unknown": 1}
    ids = [line["id"] for line in document["lines"]]
    assert ids == ["L3", "L4", "L5", "L6", "L8"]
    assert document["lines"][1]["section"] == f"1. {MICRO} {ELLIPSIS}"
    assert document["lines"][-1]["source"] == "inline"


# -- what the skill says (read as a document) -----------------------------------------


def skill_text() -> str:
    """The skill with its line breaks taken out: it is wrapped."""
    return " ".join(SKILL.read_text(encoding="utf-8").split())


def test_the_skill_names_rehearse_in_its_usage_line_and_description() -> None:
    raw = SKILL.read_text(encoding="utf-8")
    assert re.search(r"^description:.*rehears", raw, re.MULTILINE)
    assert re.search(
        r"^# /hardware-session <microscope> \[.*rehearse.*\]", raw, re.MULTILINE
    )


def test_the_skill_says_a_rehearsal_is_never_run_at_a_stand_and_never_replaces_the_pre_flight() -> (
    None
):
    text = skill_text()
    assert "A rehearsal is never run at a stand" in text
    assert "never replaces the pre-flight" in text
    assert "SMC_PROFILE=<the profile `rehearse.py rough` prints>" in text


def test_before_names_the_rehearsal_as_its_next_step_when_a_rough_stand_exists() -> (
    None
):
    text = skill_text()
    assert "rehearse.py rough <stand>" in text
    assert "Next: /hardware-session <stand> rehearse (rough stand: <profile>)" in text
    assert "no rough stand for <stand> yet: no rehearsal" in text
    # the draft is checked before it is posted
    assert "rehearse.py check <draft>" in text


def test_the_rehearsal_section_gives_the_three_verdicts_the_header_and_the_issue_rule() -> (
    None
):
    text = skill_text()
    assert "## Rehearse" in text
    assert "**passed**" in text
    assert "**failed**" in text
    assert "**needs the stand**" in text
    assert "## Rehearsal (hardware session, <date>)" in text
    assert "One issue for each cause" in text
    # a count or a text of smc's own output is read on the rehearsal's commit
    assert "never excused as the PC's" in text


def test_every_rehearse_py_command_the_skill_gives_is_a_subcommand_of_the_script() -> (
    None
):
    parser = rh.build_parser()
    action = next(
        a for a in parser._actions if isinstance(a, argparse._SubParsersAction)
    )
    subcommands = set(action.choices)
    assert subcommands == set(rh.COMMANDS)
    blocks = re.findall(
        r"```[a-z]*\n(.*?)```", SKILL.read_text(encoding="utf-8"), re.DOTALL
    )
    used = {
        found[1]
        for block in blocks
        for found in re.finditer(r"rehearse\.py\s+(\S+)", block)
    }
    assert used, "the check is vacuous: no fenced block gives a rehearse.py command"
    assert used <= subcommands
