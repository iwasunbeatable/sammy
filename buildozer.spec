[app]
title = Sammy Bot
package.name = sammybot
package.domain = ai.venice
source.dir = .
source.include_exts = py,png,jpg,json,txt
version = 3.0

requirements = python3,kivy,rust,requests,pydantic==2.12.2,pydantic-core==2.41.4,pycryptodomex,pillow,pyopenssl,openssl,libffi,numpy,imageio,moviepy,instagrapi==2.18.20

orientation = portrait
fullscreen = 0

android.permissions = INTERNET,ACCESS_NETWORK_STATE,WAKE_LOCK,FOREGROUND_SERVICE,POST_NOTIFICATIONS
android.api = 33
android.minapi = 24
android.archs = arm64-v8a
android.accept_sdk_license = True
p4a.branch = develop

[buildozer]
log_level = 2
p4a.local_recipes = /home/runner/work/sammy/sammy/recipes
