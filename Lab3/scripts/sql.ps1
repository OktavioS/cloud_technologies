param(
    [Parameter(Mandatory = $true, Position = 0)][string]$Sql
)

$tf = Join-Path $PSScriptRoot "..\terraform"
$cluster = terraform "-chdir=$tf" output -raw db_cluster_arn
$secret = terraform "-chdir=$tf" output -raw db_secret_arn
$db = terraform "-chdir=$tf" output -raw db_name

for ($i = 1; $i -le 12; $i++) {
    $raw = aws rds-data execute-statement --resource-arn $cluster --secret-arn $secret --database $db --sql $Sql --format-records-as JSON --output json 2>&1
    if ($LASTEXITCODE -eq 0) { break }
    if ("$raw" -notmatch "DatabaseResumingException") { Write-Error "$raw"; exit 1 }
    Write-Host "database is resuming, waiting..."
    Start-Sleep -Seconds 5
}

$result = $raw | Out-String | ConvertFrom-Json
if ($result.formattedRecords) {
    $result.formattedRecords | ConvertFrom-Json | Format-Table -AutoSize
} else {
    Write-Host "rows affected: $($result.numberOfRecordsUpdated)"
}
