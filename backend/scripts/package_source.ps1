param(
    [Parameter(Mandatory = $true)]
    [string]$Output,
    [switch]$Force
)

$ErrorActionPreference = 'Stop'
$projectRoot = [System.IO.Path]::GetFullPath((Join-Path $PSScriptRoot '..\..'))
$outputPath = [System.IO.Path]::GetFullPath((Join-Path (Get-Location) $Output))
if ((Test-Path -LiteralPath $outputPath) -and -not $Force) {
    throw "Output already exists: $outputPath"
}

$tempBase = [System.IO.Path]::GetTempPath()
$stagingRoot = Join-Path $tempBase ("pdw-recon-source-" + [guid]::NewGuid().ToString('N'))
$stagingRoot = [System.IO.Path]::GetFullPath($stagingRoot)
if (-not $stagingRoot.StartsWith([System.IO.Path]::GetFullPath($tempBase), [System.StringComparison]::OrdinalIgnoreCase)) {
    throw "Unsafe staging path: $stagingRoot"
}

$excludedPrefixes = @(
    'algorithms/',
    'backend/storage/',
    'backend/build/',
    'backend/dist3/',
    'backend/dist4/',
    'backend/static/assets/',
    'dataset/',
    'storage/',
    'sorted_results/',
    'release/',
    'frontend/node_modules/',
    'frontend/dist/'
)

try {
    New-Item -ItemType Directory -Path $stagingRoot | Out-Null
    $tracked = & git -C $projectRoot ls-files
    if ($LASTEXITCODE -ne 0) {
        throw 'git ls-files failed'
    }
    $copied = 0
    foreach ($relative in $tracked) {
        $normalized = $relative.Replace('\', '/')
        $excluded = $false
        foreach ($prefix in $excludedPrefixes) {
            if ($normalized.StartsWith($prefix, [System.StringComparison]::OrdinalIgnoreCase)) {
                $excluded = $true
                break
            }
        }
        if ($excluded) { continue }
        $source = Join-Path $projectRoot $relative
        if (-not (Test-Path -LiteralPath $source -PathType Leaf)) { continue }
        $target = Join-Path $stagingRoot $relative
        $targetDirectory = Split-Path -Parent $target
        New-Item -ItemType Directory -Path $targetDirectory -Force | Out-Null
        Copy-Item -LiteralPath $source -Destination $target
        $copied++
    }

    $outputDirectory = Split-Path -Parent $outputPath
    New-Item -ItemType Directory -Path $outputDirectory -Force | Out-Null
    if (Test-Path -LiteralPath $outputPath) {
        Remove-Item -LiteralPath $outputPath
    }
    Compress-Archive -Path (Join-Path $stagingRoot '*') -DestinationPath $outputPath -CompressionLevel Optimal
    $archive = Get-Item -LiteralPath $outputPath
    $hash = Get-FileHash -LiteralPath $outputPath -Algorithm SHA256
    [pscustomobject]@{
        Output = $archive.FullName
        Files = $copied
        Bytes = $archive.Length
        SHA256 = $hash.Hash
    } | ConvertTo-Json -Compress
}
finally {
    if (Test-Path -LiteralPath $stagingRoot) {
        $resolved = [System.IO.Path]::GetFullPath($stagingRoot)
        if ($resolved.StartsWith([System.IO.Path]::GetFullPath($tempBase), [System.StringComparison]::OrdinalIgnoreCase)) {
            Remove-Item -LiteralPath $resolved -Recurse -Force
        }
    }
}
