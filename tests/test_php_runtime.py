from pathlib import Path

import src.utils as utils


def test_build_php_command_uses_native_php_when_available(monkeypatch):
    monkeypatch.setattr(utils, "command_available", lambda command: True)
    cmd = utils.build_php_command("php", ["-v"])
    assert cmd == ["php", "-v"]


def test_build_php_command_falls_back_to_wsl_and_converts_paths(monkeypatch):
    monkeypatch.setattr(utils, "command_available", lambda command: False)
    monkeypatch.setattr(utils, "wsl_php_available", lambda: True)

    php_file = Path(r"D:\EDRN-master\EDRN-master (1)\EDRN-master\sample.php")
    rewrite_script = Path(r"D:\EDRN-master\EDRN-master (1)\EDRN-master\scripts\php\astsm_rewrite.php")
    cmd = utils.build_php_command(
        r"C:\missing\php.exe",
        ["-d", "display_errors=0", rewrite_script, php_file],
    )

    assert cmd[:3] == ["wsl", "bash", "-lc"]
    bash_cmd = cmd[3]
    assert bash_cmd.startswith("php ")
    assert "/mnt/d/EDRN-master/EDRN-master (1)/EDRN-master/scripts/php/astsm_rewrite.php" in bash_cmd
    assert "/mnt/d/EDRN-master/EDRN-master (1)/EDRN-master/sample.php" in bash_cmd


def test_php_command_available_accepts_wsl_php(monkeypatch):
    monkeypatch.setattr(utils, "command_available", lambda command: False)
    monkeypatch.setattr(utils, "wsl_php_available", lambda: True)
    assert utils.php_command_available(r"C:\missing\php.exe") is True
