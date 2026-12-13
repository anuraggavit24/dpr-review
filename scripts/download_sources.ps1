# Downloads the public DPR / feasibility volumes into data/real/ (git-ignored).
# Run from the repo root:  powershell -ExecutionPolicy Bypass -File scripts\download_sources.ps1
# Government sites sometimes block scripts or move files. Anything that fails is
# listed at the end: open that link in a browser and save the PDF into data\real\.

$ErrorActionPreference = "Continue"
$dest = Join-Path $PSScriptRoot "..\data\real"
New-Item -ItemType Directory -Force -Path $dest | Out-Null

$sources = @(
  @{ name = "01_NHAI_NH4_Poonamallee_Walajapet_FR_Vol1.pdf"; url = "https://nhai.gov.in/nhai/Doc/10Mar11/Feasibility%20Report.pdf" },
  @{ name = "02_NHIDCL_NH37_Imphal_Jiribam_CostEstimate.pdf"; url = "https://nhidcl.com/sites/default/files/tenders/tendors/uploads/dc685/CostEstimate.pdf" },
  @{ name = "03_NHIDCL_NH515_DPR_Vol1.pdf"; url = "https://nhidcl.com/sites/default/files/tenders/tendors/uploads/e6e15/Vol-I_Main%20Report-Sec-2%20NH-515.pdf" },
  @{ name = "04_NHIDCL_NH244_Khellani_Khanabal_DPR_Vol1.pdf"; url = "https://nhidcl.com/sites/default/files/corrigendum/volume_i_main_report.pdf" },
  @{ name = "05_NHIDCL_NH36_39_Daboka_Dimapur_Vol1.pdf"; url = "https://nhidcl.com/sites/default/files/tenders/tendors/uploads/755e9/VOLUME_I_MAINREPORT.pdf" },
  @{ name = "06_NH47_Chertalai_Thiruvananthapuram_FR_Vol1.pdf"; url = "https://environmentclearance.nic.in/writereaddata/modification/Amendment/Attach_file/020120184CH6HIL6AnnexureFFSRVolIMainReport.pdf" },
  @{ name = "07_NH543_Balaghat_Gondia_FR.pdf"; url = "https://environmentclearance.nic.in/writereaddata/Online/TOR/31_Dec_2018_152112020ZWC6P27ZFeasibilityReport-Balaghat.pdf" }
)

$headers = @{ "User-Agent" = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36" }
$failed = @()
foreach ($s in $sources) {
  $out = Join-Path $dest $s.name
  if (Test-Path $out) { Write-Host "exists   $($s.name)"; continue }
  try {
    Invoke-WebRequest -Uri $s.url -OutFile $out -Headers $headers -TimeoutSec 300
    $bytes = [System.IO.File]::ReadAllBytes($out)[0..4]
    if ([System.Text.Encoding]::ASCII.GetString($bytes) -ne "%PDF-") { throw "not a PDF (site returned an HTML page)" }
    Write-Host "ok       $($s.name)"
  } catch {
    if (Test-Path $out) { Remove-Item $out }
    Write-Host "FAILED   $($s.name): $($_.Exception.Message)"
    $failed += $s
  }
}
if ($failed.Count) {
  Write-Host "`nDownload these manually into data\real\ :"
  $failed | ForEach-Object { Write-Host "  $($_.name)  <-  $($_.url)" }
}
