from __future__ import annotations

DEFAULT_SOURCES = {
    "malicious": [
        {"name": "JohnTroony", "url": "https://github.com/JohnTroony/php-webshells.git", "branch": "master"},
        {"name": "Xl7dev", "url": "https://github.com/xl7dev/WebShell.git", "branch": "master"},
        {"name": "BlackArch", "url": "https://github.com/BlackArch/webshells.git", "branch": "master"},
    ],
    "benign": [
        {"name": "WordPress", "url": "https://github.com/WordPress/WordPress.git", "branch": "master"},
        {"name": "Yii2", "url": "https://github.com/yiisoft/yii2.git", "branch": "master"},
        {"name": "CraftCMS", "url": "https://github.com/craftcms/cms.git", "branch": "main"},
    ],
}
