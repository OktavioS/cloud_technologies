param(
    [Parameter(Position = 0)][ValidateSet("count", "peek", "redrive", "purge")][string]$Action = "count"
)

$tf = Join-Path $PSScriptRoot "..\terraform"
$queue = terraform "-chdir=$tf" output -raw queue_url
$dlq = terraform "-chdir=$tf" output -raw dlq_url
$names = "ApproximateNumberOfMessages", "ApproximateNumberOfMessagesNotVisible"

switch ($Action) {
    "count" {
        foreach ($q in @($queue, $dlq)) {
            $a = (aws sqs get-queue-attributes --queue-url $q --attribute-names $names --output json | ConvertFrom-Json).Attributes
            "{0,-28} visible={1,-6} in_flight={2}" -f ($q.Split("/")[-1]), $a.ApproximateNumberOfMessages, $a.ApproximateNumberOfMessagesNotVisible
        }
    }
    "peek" {
        $r = aws sqs receive-message --queue-url $dlq --max-number-of-messages 10 --visibility-timeout 15 --attribute-names All --output json | ConvertFrom-Json
        if (-not $r.Messages) { "DLQ is empty"; break }
        $r.Messages | ForEach-Object {
            [pscustomobject]@{
                MessageId    = $_.MessageId
                ReceiveCount = $_.Attributes.ApproximateReceiveCount
                SentAt       = [DateTimeOffset]::FromUnixTimeMilliseconds([long]$_.Attributes.SentTimestamp).ToLocalTime().ToString("HH:mm:ss")
                Body         = $_.Body
            }
        } | Sort-Object MessageId -Unique | Format-List
        "Peeked messages are hidden for 15 s, then visible in the DLQ again."
    }
    "redrive" {
        $arn = (aws sqs get-queue-attributes --queue-url $dlq --attribute-names QueueArn --output json | ConvertFrom-Json).Attributes.QueueArn
        aws sqs start-message-move-task --source-arn $arn
    }
    "purge" {
        aws sqs purge-queue --queue-url $dlq
        "DLQ purged"
    }
}
