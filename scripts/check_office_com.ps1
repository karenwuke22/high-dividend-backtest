$word = $null
$excel = $null
try {
    $word = New-Object -ComObject Word.Application
    Write-Output "WORD_OK"
} catch {
    Write-Output "WORD_NO"
    Write-Output $_.Exception.Message
} finally {
    if ($word -ne $null) {
        $word.Quit()
    }
}

try {
    $excel = New-Object -ComObject Excel.Application
    Write-Output "EXCEL_OK"
} catch {
    Write-Output "EXCEL_NO"
    Write-Output $_.Exception.Message
} finally {
    if ($excel -ne $null) {
        $excel.Quit()
    }
}
