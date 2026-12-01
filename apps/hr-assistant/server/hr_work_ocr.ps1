param([string]$ImagePath, [switch]$Layout, [string]$CropDirectory)
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = New-Object System.Text.UTF8Encoding($false)
Add-Type -AssemblyName System.Runtime.WindowsRuntime

$asTask = [System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
    $_.Name -eq 'AsTask' -and $_.IsGenericMethod -and $_.GetParameters().Count -eq 1 -and
    $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1'
} | Select-Object -First 1

function Wait-Operation($Operation, [Type]$ResultType) {
    $task = $asTask.MakeGenericMethod($ResultType).Invoke($null, @($Operation))
    $task.GetAwaiter().GetResult()
}

$storage = [Windows.Storage.StorageFile, Windows.Storage, ContentType=WindowsRuntime]
$streamType = [Windows.Storage.Streams.IRandomAccessStreamWithContentType, Windows.Storage.Streams, ContentType=WindowsRuntime]
$decoderType = [Windows.Graphics.Imaging.BitmapDecoder, Windows.Graphics.Imaging, ContentType=WindowsRuntime]
$bitmapType = [Windows.Graphics.Imaging.SoftwareBitmap, Windows.Graphics.Imaging, ContentType=WindowsRuntime]
$ocrType = [Windows.Media.Ocr.OcrEngine, Windows.Foundation, ContentType=WindowsRuntime]
$resultType = [Windows.Media.Ocr.OcrResult, Windows.Foundation, ContentType=WindowsRuntime]
$engine = $ocrType::TryCreateFromUserProfileLanguages()
if ($null -eq $engine) { exit 2 }

function Read-ImageText([string]$Path) {
    $file = Wait-Operation ($storage::GetFileFromPathAsync($Path)) $storage
    $stream = Wait-Operation ($file.OpenReadAsync()) $streamType
    try {
        $decoder = Wait-Operation ($decoderType::CreateAsync($stream)) $decoderType
        if ($decoder.PixelWidth * [int64]$decoder.PixelHeight -gt 16000000 -or
            [Math]::Max($decoder.PixelWidth, $decoder.PixelHeight) -gt $ocrType::MaxImageDimension) { exit 3 }
        $bitmap = Wait-Operation ($decoder.GetSoftwareBitmapAsync()) $bitmapType
        try { Wait-Operation ($engine.RecognizeAsync($bitmap)) $resultType }
        finally { $bitmap.Dispose() }
    } finally { $stream.Dispose() }
}

if ($CropDirectory) {
    $texts = @(foreach ($crop in Get-ChildItem -LiteralPath $CropDirectory -Filter '*.png' -File | Sort-Object Name) {
        try {
            $result = Read-ImageText $crop.FullName
            $result.Text
        } catch { '' }
    })
    [Console]::WriteLine((ConvertTo-Json -InputObject $texts -Compress))
    exit
}

$recognized = Read-ImageText $ImagePath
if ($Layout) {
    $words = @(foreach ($line in $recognized.Lines) {
        foreach ($word in $line.Words) {
            $rect = $word.BoundingRect
            [pscustomobject]@{
                text = $word.Text
                x = $rect.X
                y = $rect.Y
                width = $rect.Width
                height = $rect.Height
            }
        }
    })
    [Console]::WriteLine((ConvertTo-Json -InputObject $words -Compress))
} else {
    foreach ($line in $recognized.Lines) { [Console]::WriteLine($line.Text) }
}
