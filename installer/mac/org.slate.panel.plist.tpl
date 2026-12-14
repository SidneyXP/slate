<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<!--
  Slate LaunchAgent (macOS). Шаблон: install.command подставляет __SLATE_HOME__.
  RunAtLoad=true — панель поднимается при логине; KeepAlive=false — упавшую или
  остановленную панель launchd сам не перезапускает (иначе «Стоп» в UI
  немедленно отменялся бы). Логи launchd отдельные от logs/slate.out, который
  пишет slate-run.sh.
-->
<plist version="1.0">
<dict>
  <key>Label</key>
  <string>org.slate.panel</string>
  <key>ProgramArguments</key>
  <array>
    <string>__SLATE_HOME__/slate-run.sh</string>
  </array>
  <key>WorkingDirectory</key>
  <string>__SLATE_HOME__/monitor</string>
  <key>EnvironmentVariables</key>
  <dict>
    <key>SLATE_HOME</key>
    <string>__SLATE_HOME__</string>
  </dict>
  <key>RunAtLoad</key>
  <true/>
  <key>KeepAlive</key>
  <false/>
  <key>StandardOutPath</key>
  <string>__SLATE_HOME__/logs/launchd.out</string>
  <key>StandardErrorPath</key>
  <string>__SLATE_HOME__/logs/launchd.err</string>
  <key>ProcessType</key>
  <string>Interactive</string>
</dict>
</plist>