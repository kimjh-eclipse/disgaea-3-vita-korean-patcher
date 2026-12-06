param([Parameter(Mandatory)][string] $InputDirectory)

$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$null = [Windows.Media.Ocr.OcrEngine, Windows.Foundation, ContentType=WindowsRuntime]
$null = [Windows.Graphics.Imaging.BitmapDecoder, Windows.Foundation, ContentType=WindowsRuntime]
$null = [Windows.Storage.StorageFile, Windows.Storage, ContentType=WindowsRuntime]
$asTask = [System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
    $_.Name -eq 'AsTask' -and $_.IsGenericMethodDefinition -and
    $_.GetParameters().Length -eq 1 -and
    $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1'
} | Select-Object -First 1

function Receive-Operation($operation, [Type] $resultType) {
    $task = $asTask.MakeGenericMethod($resultType).Invoke($null, @($operation))
    $task.Wait()
    $task.Result
}

$languageType = [Windows.Globalization.Language, Windows.Globalization, ContentType=WindowsRuntime]
$engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromLanguage($languageType::new('en-US'))
if ($null -eq $engine) { $engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromUserProfileLanguages() }
if ($null -eq $engine) { throw 'No Windows OCR language is installed.' }

foreach ($item in Get-ChildItem -LiteralPath $InputDirectory -Filter '*.png' -File) {
    $file = Receive-Operation ([Windows.Storage.StorageFile]::GetFileFromPathAsync($item.FullName)) ([Windows.Storage.StorageFile])
    $streamType = [Windows.Storage.Streams.IRandomAccessStream, Windows.Storage.Streams, ContentType=WindowsRuntime]
    $stream = Receive-Operation ($file.OpenAsync([Windows.Storage.FileAccessMode]::Read)) $streamType
    try {
        $decoder = Receive-Operation ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($stream)) ([Windows.Graphics.Imaging.BitmapDecoder])
        $bitmap = Receive-Operation ($decoder.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])
        try {
            $ocrResult = Receive-Operation ($engine.RecognizeAsync($bitmap)) ([Windows.Media.Ocr.OcrResult])
            $lines = foreach ($line in $ocrResult.Lines) {
                $words = foreach ($word in $line.Words) {
                    $bounds = $word.BoundingRect
                    [ordered]@{ text = $word.Text; x = $bounds.X; y = $bounds.Y; w = $bounds.Width; h = $bounds.Height }
                }
                [ordered]@{ text = $line.Text; words = @($words) }
            }
            [ordered]@{ image = $item.BaseName; text = $ocrResult.Text; lines = @($lines) } | ConvertTo-Json -Depth 6 -Compress
        } finally { $bitmap.Dispose() }
    } finally { $stream.Dispose() }
}
