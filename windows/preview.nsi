; Cross-build the same assembled application on a non-Windows host with NSIS 3.
Unicode true
!include "x64.nsh"
Name "Local Notebook Preview"
OutFile "../Local-Notebook-0.3.0-Preview-x64.exe"
InstallDir "$LOCALAPPDATA\Programs\Local Notebook Preview"
RequestExecutionLevel user
Icon "../bundle/book.ico"
SetCompressor /SOLID lzma
!include "MUI2.nsh"
!insertmacro MUI_PAGE_INSTFILES
!define MUI_FINISHPAGE_RUN "$INSTDIR\runtime\pythonw.exe"
!define MUI_FINISHPAGE_RUN_PARAMETERS '"$INSTDIR\launch.py"'
!define MUI_FINISHPAGE_RUN_TEXT "Launch Local Notebook"
!insertmacro MUI_PAGE_FINISH
UninstPage uninstConfirm
Uninst!include "MUI2.nsh"
!insertmacro MUI_PAGE_INSTFILES
!define MUI_FINISHPAGE_RUN "$INSTDIR\runtime\pythonw.exe"
!define MUI_FINISHPAGE_RUN_PARAMETERS '"$INSTDIR\launch.py"'
!define MUI_FINISHPAGE_RUN_TEXT "Launch Local Notebook"
!insertmacro MUI_PAGE_FINISH
!define UninstallKey "Software\Microsoft\Windows\CurrentVersion\Uninstall\LocalNotebookPreview"
!define EdgeKey "Software\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}"

Function .onInit
  ${IfNot} ${RunningX64}
    MessageBox MB_OK "Local Notebook requires 64-bit Windows."
    Abort
  ${EndIf}
  ReadRegStr $0 HKLM "${EdgeKey}" "pv"
  ${If} $0 == ""
    ReadRegStr $0 HKCU "${EdgeKey}" "pv"
  ${EndIf}
  ${If} $0 == ""
    MessageBox MB_OK "Install the Microsoft Edge WebView2 Runtime, then run Setup again."
    ExecShell "open" "https://developer.microsoft.com/microsoft-edge/webview2/"
    Abort
  ${EndIf}
FunctionEnd

Section
  SetOutPath "$INSTDIR"
  File /r "../bundle/*"
  WriteUninstaller "$INSTDIR\Uninstall.exe"
  CreateShortcut "$SMPROGRAMS\Local Notebook Preview.lnk" "$INSTDIR\runtime\pythonw.exe" '"$INSTDIR\launch.py"' "$INSTDIR\book.ico"
  CreateShortcut "$DESKTOP\Local Notebook Preview.lnk" "$INSTDIR\runtime\pythonw.exe" '"$INSTDIR\launch.py"' "$INSTDIR\book.ico"
  WriteRegStr HKCU "${UninstallKey}" "DisplayName" "Local Notebook Preview"
  WriteRegStr HKCU "${UninstallKey}" "DisplayVersion" "0.3.0"
  WriteRegStr HKCU "${UninstallKey}" "DisplayIcon" "$INSTDIR\book.ico"
  WriteRegStr HKCU "${UninstallKey}" "UninstallString" '"$INSTDIR\Uninstall.exe"'
SectionEnd

Section "Uninstall"
  Delete "$SMPROGRAMS\Local Notebook Preview.lnk"
  Delete "$DESKTOP\Local Notebook Preview.lnk"
  DeleteRegKey HKCU "${UninstallKey}"
  RMDir /r "$INSTDIR\runtime"
  RMDir /r "$INSTDIR\assets"
  Delete "$INSTDIR\book.ico"
  Delete "$INSTDIR\app.py"
  Delete "$INSTDIR\launch.py"
  Delete "$INSTDIR\providers.py"
  Delete "$INSTDIR\retrieval.py"
  Delete "$INSTDIR\LICENSE"
  Delete "$INSTDIR\index.html"
  Delete "$INSTDIR\Uninstall.exe"
  RMDir "$INSTDIR"
SectionEnd
