# Read users.csv (who + what access), look each username up in AD with [adsisearcher],
# and write ad_users.csv for `python manage.py import_members`.
# Run on a domain-joined Windows machine, logged in with a domain account (no password needed).
#
# users.csv columns:  username,app,role,areas
#   app    executive_mfg_dashboard (empty = create the member only)
#   role   User | Staff | Supervisor | Manager
#   areas  CNBU4|CNBU5   or   *  for all areas
#
#   .\scripts\export_ad_users.ps1 -InputFile users.csv
#   python manage.py import_members ad_users.csv --dry-run
param(
    [Parameter(Mandatory)][string]$InputFile,
    [string]$Out = "ad_users.csv"
)

function Get-Prop($r, $name) { if ($r.Properties[$name].Count) { [string]$r.Properties[$name][0] } else { "" } }

$rows = foreach ($row in (Import-Csv $InputFile | Where-Object { $_.username -and $_.username.Trim() })) {
    $u = $row.username.Trim()
    $r = ([adsisearcher]"(sAMAccountName=$u)").FindOne()
    if (-not $r) { Write-Warning "not found in AD: $u"; continue }
    if ([int](Get-Prop $r "useraccountcontrol") -band 2) { Write-Warning "disabled in AD, skipped: $u"; continue }

    # Same fields as the sign-in (apps/accounts/ad.py).
    $emp = Get-Prop $r "employeeid"
    if (-not $emp) { $emp = Get-Prop $r "extensionattribute15" }
    [pscustomobject]@{
        username   = (Get-Prop $r "samaccountname").ToLower()
        emp_id     = $emp
        name       = Get-Prop $r "displayname"
        email      = Get-Prop $r "mail"
        department = Get-Prop $r "department"
        app        = "$($row.app)".Trim()
        role       = "$($row.role)".Trim()
        areas      = "$($row.areas)".Trim()
    }
}

$rows | Export-Csv -Path $Out -NoTypeInformation -Encoding UTF8
Write-Host "Wrote $(@($rows).Count) users to $Out"
