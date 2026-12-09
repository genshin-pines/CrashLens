param(
    [ValidateSet('ModelScope', 'HuggingFace')]
    [string]$Provider = 'ModelScope'
)

$ErrorActionPreference = 'Stop'
$weights = Join-Path (Split-Path -Parent $PSScriptRoot) 'weights'
New-Item -ItemType Directory -Path $weights -Force | Out-Null
$sources = @{
    ModelScope = 'https://modelscope.cn/models/Qwen/Qwen3-VL-2B-Instruct-GGUF/resolve/master'
    HuggingFace = 'https://huggingface.co/Qwen/Qwen3-VL-2B-Instruct-GGUF/resolve/52d6c8ffea26cc873ac5ad116f8631268d7eb503'
}
$files = @(
    @{
        Name = 'Qwen3VL-2B-Instruct-Q4_K_M.gguf'
        Target = 'qwen-modelscope.gguf'
        Sha256 = '089d75c52f4b7ffc56ba998ffc50aae89fcafc755f9e7208aacca281dca6c2ae'
    }
    @{
        Name = 'mmproj-Qwen3VL-2B-Instruct-Q8_0.gguf'
        Target = 'mmproj-modelscope.gguf'
        Sha256 = 'f9a68fabba69c3b81e153367b2c7521030b0fa8bb0de400c9599c8e6725f9c82'
    }
)
foreach ($file in $files) {
    $target = Join-Path $weights $file.Target
    if ((Test-Path -LiteralPath $target) -and (Get-FileHash -LiteralPath $target).Hash -eq $file.Sha256) {
        Write-Host "Verified $($file.Target)"
        continue
    }
    $partial = "$target.part"
    curl.exe --fail --location --retry 3 "$($sources[$Provider])/$($file.Name)" --output $partial
    if ($LASTEXITCODE -ne 0) {
        throw "Download failed: $($file.Name)"
    }
    if ((Get-FileHash -LiteralPath $partial).Hash -ne $file.Sha256) {
        throw "SHA-256 mismatch: $($file.Name)"
    }
    Move-Item -LiteralPath $partial -Destination $target -Force
    Write-Host "Verified $($file.Target)"
}
