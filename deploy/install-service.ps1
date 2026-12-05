# Install mfg_hub as an NSSM service (THBPOWARROOM IIS Setup & Deployment Guide, 3.4). Run in PowerShell as Administrator.
# Before: pip install -r requirements.txt, manage.py check / migrate / collectstatic --noinput, and a production .env.
$svc    = "THB-MFG-Hub-BE"
$python = "D:\Backend\.django-env\Scripts\python.exe"
$app    = "D:\Backend\mfg-hub-be"                 # folder containing manage.py
$log    = "D:\THBPOWARROOM\logs\mfg-hub-be"
$port   = 20100                                   # must match both rules in rolling-tracker public/web.config

New-Item -ItemType Directory -Force -Path $log | Out-Null
nssm install $svc $python
nssm set $svc AppParameters "-m uvicorn config.asgi:application --host 127.0.0.1 --port $port --workers 2 --proxy-headers --forwarded-allow-ips 127.0.0.1"
nssm set $svc AppDirectory $app
nssm set $svc DisplayName "THBPOWARROOM - MFG Hub BE (127.0.0.1:$port)"
nssm set $svc Start SERVICE_AUTO_START
nssm set $svc DependOnService postgresql-x64-16   # start after PostgreSQL; check the name with Get-Service *postgres*
nssm set $svc AppStdout "$log\stdout.log"
nssm set $svc AppStderr "$log\stderr.log"
nssm set $svc AppRotateFiles 1
nssm set $svc AppRotateOnline 1
nssm set $svc AppRotateBytes 10485760
nssm set $svc AppExit Default Restart
# Prefix comes from X-Forwarded-Prefix (option A), so no DJANGO_SCRIPT_PREFIX here.
nssm set $svc AppEnvironmentExtra PYTHONUNBUFFERED=1
nssm start $svc
