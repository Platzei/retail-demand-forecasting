param(
    [string]$Docx = (Join-Path $PSScriptRoot '..\deliverables\report.docx'),
    [string]$Pdf = (Join-Path $PSScriptRoot '..\deliverables\report.pdf')
)

# Microsoft Word refreshes the automatic contents and exports the same layout to PDF.
$ErrorActionPreference = 'Stop'
$reportInput = (Resolve-Path -LiteralPath $Docx).Path
$reportOutput = [System.IO.Path]::GetFullPath($Pdf)
$reportWord = New-Object -ComObject Word.Application
$reportWord.Visible = $false
$reportWord.DisplayAlerts = 0
$reportDocument = $null
try {
    $reportDocument = $reportWord.Documents.Open($reportInput, $false, $false, $false)
    $reportDocument.Fields.Update() | Out-Null
    foreach ($reportToc in $reportDocument.TablesOfContents) {
        $reportToc.Update()
        $reportToc.Range.Font.Name = 'Times New Roman'
        $reportToc.Range.Font.Size = 14
        $reportToc.Range.ParagraphFormat.LeftIndent = 0
        $reportToc.Range.ParagraphFormat.FirstLineIndent = 0
        $reportToc.Range.ParagraphFormat.SpaceBefore = 0
        $reportToc.Range.ParagraphFormat.SpaceAfter = 0
        $reportToc.Range.ParagraphFormat.LineSpacingRule = 1
    }
    $reportDocument.Repaginate()
    foreach ($reportToc in $reportDocument.TablesOfContents) { $reportToc.UpdatePageNumbers() }
    $reportDocument.Save()
    $reportDocument.ExportAsFixedFormat($reportOutput, 17, $false, 0, 0, 1, 1, 0, $true)
    Write-Output ('Pages: ' + $reportDocument.ComputeStatistics(2))
} finally {
    if ($null -ne $reportDocument) {
        $reportDocument.Close(0)
        [Runtime.InteropServices.Marshal]::ReleaseComObject($reportDocument) | Out-Null
    }
    $reportWord.Quit(0)
    [Runtime.InteropServices.Marshal]::ReleaseComObject($reportWord) | Out-Null
}
