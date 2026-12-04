; litwik setup for Windows: installs litwik for this user, with no administrator.
;
; Built by packaging/make_installers.py windows, which runs
;   makensis /DVERSION=<version> /DLAUNCHERS=<launchers folder> /DOUT=<temp file> packaging/windows/litwik.nsi
; The three PyApp launchers (litwik-<version>-x86_64-pc-windows-msvc-{cpu,cu126,cu128}.exe) are packed in; the chosen
; one becomes <program folder>\litwik.exe, with its Python in <program folder>\python (PYAPP_INSTALL_DIR_LITWIK).
;
; Usage:  setup.exe [/S] [/BUILD=cpu|cu126|cu128] [/MODELS=DIR] [/NOMODELS] [/D=DIR]
;   /S         silent: no pages; the folders and the build come from the options, the earlier install and the pick
;   /BUILD=    the PyTorch build; without it, the one pick_build.ps1 picks for this computer's NVIDIA cards
;   /MODELS=   the models folder; without it, the earlier install's, else %LOCALAPPDATA%\litwik\models
;   /NOMODELS  download no models now (get-models --no-download only saves the folder)
;   /D=        the program folder (last on the line, no quotes); without it, the earlier install's, else
;              %LOCALAPPDATA%\Programs\litwik
;
; <program folder>\litwik-setup.txt (build=, version=, done=, models= lines; UTF-16LE with no BOM, unlike Linux's UTF-8) reads done=0 before anything
; else is written, and done=1 only after the last step: a run that finds anything else installs Python again. The
; uninstaller removes only a folder that holds litwik-setup.txt; the models folder, the wikis and .litwik stay.
; Exit code (silent): 0 done, 1 not finished (run it again), 2 refused (nothing written).

Unicode true
RequestExecutionLevel user
ManifestDPIAware true
SetCompressor /SOLID lzma

!ifndef VERSION
  !error "VERSION is not defined: build with packaging/make_installers.py windows"
!endif
!ifndef LAUNCHERS
  !error "LAUNCHERS is not defined: build with packaging/make_installers.py windows"
!endif
!ifndef OUT
  !error "OUT is not defined: build with packaging/make_installers.py windows"
!endif

!include MUI2.nsh
!include nsDialogs.nsh
!include LogicLib.nsh
!include FileFunc.nsh
!include WinMessages.nsh
!include x64.nsh

!define SETUP_FILE "litwik-setup.txt"
!define UNINSTALL_KEY "Software\Microsoft\Windows\CurrentVersion\Uninstall\litwik"
!define ENV_NAME "PYAPP_INSTALL_DIR_LITWIK"
!define LAUNCHER "${LAUNCHERS}\litwik-${VERSION}-x86_64-pc-windows-msvc"
!define ERROR_ALREADY_EXISTS 183

Name "litwik ${VERSION}"
OutFile "${OUT}"
InstallDir "$LOCALAPPDATA\Programs\litwik"
; An upgrade goes where the earlier install is (one litwik per user).
InstallDirRegKey HKCU "${UNINSTALL_KEY}" "InstallLocation"
ShowInstDetails show
ShowUninstDetails show

Var Models        ; the models folder
Var Build         ; cpu, cu126 or cu128
Var Pick          ; the build pick_build.ps1 picked
Var Cards         ; its card lines
Var NoModels      ; 1 with /NOMODELS
Var Refusal       ; what a check refuses, "" when nothing
Var SetupVersion  ; the version= that WriteSetup writes
Var Done          ; the done= that WriteSetup writes
Var OldFound
Var OldBuild
Var OldVersion
Var OldDone
Var OldModels
Var ModelsField
Var RadioCpu
Var RadioCu126
Var RadioCu128

; --- pages ---------------------------------------------------------------------------------------------------------
!define MUI_ABORTWARNING
!define MUI_DIRECTORYPAGE_TEXT_TOP "Folder for the litwik program and its Python. Uninstalling removes it; the models folder, the wikis and .litwik stay."
!define MUI_PAGE_CUSTOMFUNCTION_LEAVE DirLeave
!insertmacro MUI_PAGE_DIRECTORY
Page custom ModelsPage ModelsLeave
Page custom BuildPage BuildLeave
!insertmacro MUI_PAGE_INSTFILES
!define MUI_FINISHPAGE_RUN "$INSTDIR\litwik.exe"
!define MUI_FINISHPAGE_RUN_TEXT "Open litwik"
!insertmacro MUI_PAGE_FINISH

!insertmacro MUI_UNPAGE_CONFIRM
!insertmacro MUI_UNPAGE_INSTFILES

!insertmacro MUI_LANGUAGE "English"

; --- helpers -------------------------------------------------------------------------------------------------------
!macro TRIM_NEWLINES var  ; drops CR and LF at both ends of var
  ${Do}
    StrCpy $R5 ${var} 1 -1
    ${If} $R5 != "$\r"
    ${AndIf} $R5 != "$\n"
      ${ExitDo}
    ${EndIf}
    StrCpy ${var} ${var} -1
  ${Loop}
  ${Do}
    StrCpy $R5 ${var} 1
    ${If} $R5 != "$\r"
    ${AndIf} $R5 != "$\n"
      ${ExitDo}
    ${EndIf}
    StrCpy ${var} ${var} "" 1
  ${Loop}
!macroend

; The mutex litwik-setup, held until this process ends: a second setup or uninstall while one runs is refused.
!macro TAKE_MUTEX
  System::Call 'kernel32::CreateMutex(p 0, i 0, t "litwik-setup") p .r0 ?e'
  Pop $1
  ${If} $1 = ${ERROR_ALREADY_EXISTS}
    MessageBox MB_OK|MB_ICONSTOP "another litwik setup is running" /SD IDOK
    SetErrorLevel 2
    Abort
  ${EndIf}
!macroend

; ReadSetup: the key=value lines of $INSTDIR\litwik-setup.txt, read line by line (never run), into Old*.
; WriteSetup: build=$Build version=$SetupVersion done=$Done models=$Models into it: the first write straight to the
; file, later ones through a new temp file in $INSTDIR moved over it. The error flag is set when it failed.
!macro SETUP_FILE_FUNCTIONS un
Function ${un}ReadSetup
  StrCpy $OldFound 0
  StrCpy $OldBuild ""
  StrCpy $OldVersion ""
  StrCpy $OldDone ""
  StrCpy $OldModels ""
  ${IfNot} ${FileExists} "$INSTDIR\${SETUP_FILE}"
    Return
  ${EndIf}
  StrCpy $OldFound 1
  ClearErrors
  FileOpen $R8 "$INSTDIR\${SETUP_FILE}" r
  ${If} ${Errors}
    Return
  ${EndIf}
  ${Do}
    ClearErrors
    FileReadUTF16LE $R8 $R9
    ${If} ${Errors}
      ${ExitDo}
    ${EndIf}
    !insertmacro TRIM_NEWLINES $R9
    StrCpy $R6 $R9 6
    ${If} $R6 S== "build="
      StrCpy $OldBuild $R9 "" 6
    ${EndIf}
    StrCpy $R6 $R9 8
    ${If} $R6 S== "version="
      StrCpy $OldVersion $R9 "" 8
    ${EndIf}
    StrCpy $R6 $R9 5
    ${If} $R6 S== "done="
      StrCpy $OldDone $R9 "" 5
    ${EndIf}
    StrCpy $R6 $R9 7
    ${If} $R6 S== "models="
      StrCpy $OldModels $R9 "" 7
    ${EndIf}
  ${Loop}
  FileClose $R8
  ClearErrors
FunctionEnd

Function ${un}WriteSetup
  ClearErrors
  ${If} ${FileExists} "$INSTDIR\${SETUP_FILE}"
    GetTempFileName $R9 "$INSTDIR"
    ${If} $R9 == ""
      SetErrors
      Return
    ${EndIf}
  ${Else}
    StrCpy $R9 "$INSTDIR\${SETUP_FILE}"
  ${EndIf}
  ClearErrors
  FileOpen $R8 "$R9" w
  ${If} ${Errors}
    Delete "$R9"
    SetErrors
    Return
  ${EndIf}
  FileWriteUTF16LE $R8 "build=$Build$\r$\nversion=$SetupVersion$\r$\ndone=$Done$\r$\nmodels=$Models$\r$\n"
  FileClose $R8
  ${If} ${Errors}
    Delete "$R9"
    SetErrors
    Return
  ${EndIf}
  ${If} $R9 != "$INSTDIR\${SETUP_FILE}"
    ; MOVEFILE_REPLACE_EXISTING: the old file is replaced in one step, never missing
    System::Call 'kernel32::MoveFileEx(t R9, t "$INSTDIR\${SETUP_FILE}", i 1) i .R8'
    ${If} $R8 = 0
      Delete "$R9"
      SetErrors
    ${EndIf}
  ${EndIf}
FunctionEnd
!macroend
!insertmacro SETUP_FILE_FUNCTIONS ""
!insertmacro SETUP_FILE_FUNCTIONS "un."

; FullPath: $R0 made a full path (GetFullPathName), without a trailing \ (a drive root keeps it).
Function FullPath
  System::Call 'kernel32::GetFullPathName(t R0, i ${NSIS_MAX_STRLEN}, t .R1, p 0) i .R2'
  ${If} $R2 > 0
  ${AndIf} $R2 < ${NSIS_MAX_STRLEN}
    StrCpy $R0 $R1
  ${EndIf}
  ${Do}
    StrCpy $R1 $R0 1 -1
    StrLen $R2 $R0
    ${If} $R1 != "\"
    ${OrIf} $R2 <= 3
      ${ExitDo}
    ${EndIf}
    StrCpy $R0 $R0 -1
  ${Loop}
FunctionEnd

; Within: $R2 = 1 when the full path $R0 is the full path $R1 or inside it (case does not matter), else 0.
Function Within
  StrCpy $R2 0
  ${If} $R0 == $R1
    StrCpy $R2 1
    Return
  ${EndIf}
  StrCpy $R3 $R1 1 -1
  ${If} $R3 == "\"
    StrCpy $R3 $R1
  ${Else}
    StrCpy $R3 "$R1\"
  ${EndIf}
  StrLen $R4 $R3
  StrCpy $R5 $R0 $R4
  ${If} $R5 == $R3
    StrCpy $R2 1
  ${EndIf}
FunctionEnd

; CheckProgramFolder: $Refusal for the program folder ($INSTDIR), "" when it may be written.
Function CheckProgramFolder
  StrCpy $Refusal ""
  StrCpy $R0 $INSTDIR
  Call FullPath
  StrCpy $R7 $R0
  ; another install: its uninstall key names another folder
  ReadRegStr $R6 HKCU "${UNINSTALL_KEY}" "InstallLocation"
  ${If} $R6 != ""
    StrCpy $R0 $R6
    Call FullPath
    ${If} $R0 != $R7
      StrCpy $Refusal "litwik is installed in $R6: uninstall it first"
      Return
    ${EndIf}
  ${EndIf}
  ; a folder that is not empty and holds no litwik-setup.txt is not litwik's (a file there counts as not empty)
  ${If} ${FileExists} "$R7\${SETUP_FILE}\*.*"
    StrCpy $Refusal "$R7\${SETUP_FILE} is not a file"
    Return
  ${EndIf}
  ${IfNot} ${FileExists} "$R7\${SETUP_FILE}"
    StrCpy $R6 0
    ${If} ${FileExists} "$R7\*.*"
      ClearErrors
      FindFirst $R4 $R5 "$R7\*"
      ${DoUntil} $R5 == ""
        ${If} $R5 != "."
        ${AndIf} $R5 != ".."
          StrCpy $R6 1
          ${ExitDo}
        ${EndIf}
        FindNext $R4 $R5
      ${Loop}
      FindClose $R4
      ClearErrors
    ${ElseIf} ${FileExists} "$R7"
      StrCpy $R6 1
    ${EndIf}
    ${If} $R6 = 1
      StrCpy $Refusal "$R7 holds files that are not litwik's (no ${SETUP_FILE}): choose an empty folder"
      Return
    ${EndIf}
  ${EndIf}
FunctionEnd

; CheckFolders: CheckProgramFolder, then the models folder: given, and neither folder equal to or inside the other.
; $Models becomes its full path.
Function CheckFolders
  Call CheckProgramFolder
  ${If} $Refusal != ""
    Return
  ${EndIf}
  ${If} $Models == ""
    StrCpy $Refusal "give a folder for the search models"
    Return
  ${EndIf}
  StrCpy $R0 $Models
  Call FullPath
  StrCpy $Models $R0
  StrCpy $R0 $INSTDIR
  Call FullPath
  StrCpy $R7 $R0
  StrCpy $R0 $Models
  StrCpy $R1 $R7
  Call Within
  StrCpy $R6 $R2
  StrCpy $R0 $R7
  StrCpy $R1 $Models
  Call Within
  ${If} $R6 = 1
  ${OrIf} $R2 = 1
    StrCpy $Refusal "the models folder $Models and the program folder $R7 overlap: choose two separate folders"
  ${EndIf}
FunctionEnd

; DefaultModels: $Models, when no /MODELS= and no page gave it: the earlier install's, else the default.
Function DefaultModels
  ${If} $Models == ""
    Call ReadSetup
    ${If} $OldModels != ""
      StrCpy $Models $OldModels
    ${Else}
      StrCpy $Models "$LOCALAPPDATA\litwik\models"
    ${EndIf}
  ${EndIf}
FunctionEnd

; PickBuild: $Pick and $Cards from pick_build.ps1 (its first line, then the card lines); cpu when it gives no build.
Function PickBuild
  StrCpy $Pick "cpu"
  StrCpy $Cards ""
  InitPluginsDir
  File "/oname=$PLUGINSDIR\pick_build.ps1" "${__FILEDIR__}\pick_build.ps1"
  ; the 64-bit PowerShell: in this 32-bit process, System32 (where the driver puts nvidia-smi) is SysWOW64 otherwise
  ${If} ${RunningX64}
    ${DisableX64FSRedirection}
  ${EndIf}
  nsExec::ExecToStack '"$SYSDIR\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -ExecutionPolicy Bypass -File "$PLUGINSDIR\pick_build.ps1"'
  Pop $0
  Pop $1
  ${If} ${RunningX64}
    ${EnableX64FSRedirection}
  ${EndIf}
  ${If} $0 != "0"
    Return
  ${EndIf}
  !insertmacro TRIM_NEWLINES $1
  StrLen $3 $1
  StrCpy $2 0
  ${DoWhile} $2 < $3
    StrCpy $4 $1 1 $2
    ${If} $4 == "$\r"
    ${OrIf} $4 == "$\n"
      ${ExitDo}
    ${EndIf}
    IntOp $2 $2 + 1
  ${Loop}
  StrCpy $5 $1 $2
  StrCpy $Cards $1 "" $2
  !insertmacro TRIM_NEWLINES $Cards
  ${If} $5 S== "cpu"
  ${OrIf} $5 S== "cu126"
  ${OrIf} $5 S== "cu128"
    StrCpy $Pick $5
  ${EndIf}
FunctionEnd

!macro REFUSE text  ; a message (silent: none), exit code 2, nothing written
  MessageBox MB_OK|MB_ICONSTOP "${text}" /SD IDOK
  DetailPrint "${text}"
  SetErrorLevel 2
  Abort
!macroend

!macro NOT_FINISHED
  DetailPrint "install not finished: run the installer again"
  SetErrorLevel 1
  Abort
!macroend

; --- start ---------------------------------------------------------------------------------------------------------
Function .onInit
  !insertmacro TAKE_MUTEX
  StrCpy $Models ""
  StrCpy $Build ""
  StrCpy $NoModels 0
  ${GetParameters} $R0
  ClearErrors
  ${GetOptions} $R0 "/BUILD=" $R1
  ${IfNot} ${Errors}
    ${If} $R1 S== "cpu"
    ${OrIf} $R1 S== "cu126"
    ${OrIf} $R1 S== "cu128"
      StrCpy $Build $R1
    ${Else}
      !insertmacro REFUSE "/BUILD= is cpu, cu126 or cu128, not $R1"
    ${EndIf}
  ${EndIf}
  ClearErrors
  ${GetOptions} $R0 "/MODELS=" $R1
  ${IfNot} ${Errors}
    ${If} $R1 == ""
      !insertmacro REFUSE "/MODELS= needs a folder"
    ${EndIf}
    StrCpy $Models $R1
  ${EndIf}
  ClearErrors
  ${GetOptions} $R0 "/NOMODELS" $R1
  ${IfNot} ${Errors}
    StrCpy $NoModels 1
  ${EndIf}
  ClearErrors
  Call PickBuild
  ${If} $Build == ""
    StrCpy $Build $Pick
  ${EndIf}
FunctionEnd

Function DirLeave
  Call CheckProgramFolder
  ${If} $Refusal != ""
    MessageBox MB_OK|MB_ICONSTOP "$Refusal"
    Abort
  ${EndIf}
FunctionEnd

Function ModelsPage
  Call DefaultModels
  !insertmacro MUI_HEADER_TEXT "Search models" "Folder for the search models"
  nsDialogs::Create 1018
  Pop $0
  ${If} $0 == error
    Abort
  ${EndIf}
  ${NSD_CreateLabel} 0 0 100% 24u "The setup downloads the search models into this folder. Every wiki on this computer uses them; uninstalling litwik keeps the folder."
  Pop $0
  ${NSD_CreateText} 0 30u 78% 12u "$Models"
  Pop $ModelsField
  ${NSD_CreateBrowseButton} 80% 29u 20% 14u "Browse..."
  Pop $0
  ${NSD_OnClick} $0 ModelsBrowse
  nsDialogs::Show
FunctionEnd

Function ModelsBrowse
  Pop $0  ; the button
  ${NSD_GetText} $ModelsField $1
  nsDialogs::SelectFolderDialog "Folder for the search models" "$1"
  Pop $1
  ${If} $1 != error
  ${AndIf} $1 != ""
    ${NSD_SetText} $ModelsField "$1"
  ${EndIf}
FunctionEnd

Function ModelsLeave
  ${NSD_GetText} $ModelsField $Models
  Call CheckFolders
  ${If} $Refusal != ""
    MessageBox MB_OK|MB_ICONSTOP "$Refusal"
    Abort
  ${EndIf}
FunctionEnd

Function BuildPage
  !insertmacro MUI_HEADER_TEXT "PyTorch build" "Picked for this computer: $Pick"
  nsDialogs::Create 1018
  Pop $0
  ${If} $0 == error
    Abort
  ${EndIf}
  ${If} $Cards == ""
    StrCpy $1 "NVIDIA cards: none found"
  ${Else}
    StrCpy $1 "NVIDIA cards:$\r$\n$Cards"
  ${EndIf}
  ${NSD_CreateLabel} 0 0 100% 60u "$1"
  Pop $0
  ${NSD_CreateRadioButton} 0 66u 100% 12u "cpu: any computer (no graphics card used)"
  Pop $RadioCpu
  ${NSD_CreateRadioButton} 0 82u 100% 12u "cu126: NVIDIA GTX 9xx and 10xx (CUDA 12.6)"
  Pop $RadioCu126
  ${NSD_CreateRadioButton} 0 98u 100% 12u "cu128: NVIDIA RTX 20xx and newer (CUDA 12.8)"
  Pop $RadioCu128
  ${If} $Build S== "cu128"
    ${NSD_Check} $RadioCu128
  ${ElseIf} $Build S== "cu126"
    ${NSD_Check} $RadioCu126
  ${Else}
    ${NSD_Check} $RadioCpu
  ${EndIf}
  nsDialogs::Show
FunctionEnd

Function BuildLeave
  ${NSD_GetState} $RadioCu128 $0
  ${NSD_GetState} $RadioCu126 $1
  ${If} $0 = ${BST_CHECKED}
    StrCpy $Build "cu128"
  ${ElseIf} $1 = ${BST_CHECKED}
    StrCpy $Build "cu126"
  ${Else}
    StrCpy $Build "cpu"
  ${EndIf}
FunctionEnd

; --- install -------------------------------------------------------------------------------------------------------
Section "litwik" SecLitwik
  SectionIn RO
  ; the checks again, before the first write (silent mode runs no pages)
  Call DefaultModels
  Call CheckFolders
  ${If} $Refusal != ""
    !insertmacro REFUSE "$Refusal"
  ${EndIf}

  Call ReadSetup
  ClearErrors
  CreateDirectory "$INSTDIR"
  StrCpy $SetupVersion "${VERSION}"
  StrCpy $Done 0
  Call WriteSetup
  ${If} ${Errors}
    !insertmacro NOT_FINISHED
  ${EndIf}

  ${If} $OldFound != 1
  ${OrIf} $OldBuild S!= $Build
  ${OrIf} $OldVersion S!= "${VERSION}"
  ${OrIf} $OldDone S!= "1"
    DetailPrint "removing $INSTDIR\python"
    RMDir /r "$INSTDIR\python"
    ${If} ${FileExists} "$INSTDIR\python\*.*"
      DetailPrint "$INSTDIR\python was not removed (is litwik running?)"
      !insertmacro NOT_FINISHED
    ${EndIf}
  ${EndIf}

  ; the chosen launcher, through a new temp file moved over litwik.exe
  ClearErrors
  GetTempFileName $1 "$INSTDIR"
  ${If} $1 == ""
    !insertmacro NOT_FINISHED
  ${EndIf}
  ${If} $Build S== "cu128"
    File "/oname=$1" "${LAUNCHER}-cu128.exe"
  ${ElseIf} $Build S== "cu126"
    File "/oname=$1" "${LAUNCHER}-cu126.exe"
  ${Else}
    File "/oname=$1" "${LAUNCHER}-cpu.exe"
  ${EndIf}
  ${If} ${Errors}
    Delete "$1"
    !insertmacro NOT_FINISHED
  ${EndIf}
  System::Call 'kernel32::MoveFileEx(t r1, t "$INSTDIR\litwik.exe", i 1) i .r2'
  ${If} $2 = 0
    Delete "$1"
    DetailPrint "$INSTDIR\litwik.exe was not replaced (is litwik running?)"
    !insertmacro NOT_FINISHED
  ${EndIf}
  DetailPrint "litwik.exe: the $Build build"

  ; where PyApp puts litwik's Python: for this user, and for this process (get-models runs next)
  ClearErrors
  WriteRegStr HKCU "Environment" "${ENV_NAME}" "$INSTDIR\python"
  ${If} ${Errors}
    !insertmacro NOT_FINISHED
  ${EndIf}
  System::Call 'Kernel32::SetEnvironmentVariable(t "PYAPP_INSTALL_DIR_LITWIK", t "$INSTDIR\python")'
  SendMessage ${HWND_BROADCAST} ${WM_SETTINGCHANGE} 0 "STR:Environment" /TIMEOUT=5000

  ; the models folder in quotes: a trailing \ is doubled, so it does not escape the quote
  StrCpy $1 $Models
  StrCpy $2 $1 1 -1
  ${If} $2 == "\"
    StrCpy $1 "$1\"
  ${EndIf}
  DetailPrint "litwik get-models --dir $Models (the first run also sets up litwik's Python)"
  ${If} $NoModels = 1
    nsExec::ExecToLog '"$INSTDIR\litwik.exe" get-models --dir "$1" --no-download'
  ${Else}
    nsExec::ExecToLog '"$INSTDIR\litwik.exe" get-models --dir "$1"'
  ${EndIf}
  Pop $0
  ${If} $0 != "0"
    DetailPrint "litwik get-models: exit $0"
    !insertmacro NOT_FINISHED
  ${EndIf}

  ClearErrors
  CreateShortCut "$SMPROGRAMS\litwik.lnk" "$INSTDIR\litwik.exe"
  WriteUninstaller "$INSTDIR\uninstall.exe"
  WriteRegStr HKCU "${UNINSTALL_KEY}" "DisplayName" "litwik"
  WriteRegStr HKCU "${UNINSTALL_KEY}" "DisplayVersion" "${VERSION}"
  WriteRegStr HKCU "${UNINSTALL_KEY}" "DisplayIcon" "$INSTDIR\litwik.exe"
  WriteRegStr HKCU "${UNINSTALL_KEY}" "InstallLocation" "$INSTDIR"
  WriteRegStr HKCU "${UNINSTALL_KEY}" "UninstallString" '"$INSTDIR\uninstall.exe"'
  WriteRegStr HKCU "${UNINSTALL_KEY}" "QuietUninstallString" '"$INSTDIR\uninstall.exe" /S'
  WriteRegDWORD HKCU "${UNINSTALL_KEY}" "NoModify" 1
  WriteRegDWORD HKCU "${UNINSTALL_KEY}" "NoRepair" 1
  ${If} ${Errors}
    !insertmacro NOT_FINISHED
  ${EndIf}

  StrCpy $Done 1
  Call WriteSetup
  ${If} ${Errors}
    !insertmacro NOT_FINISHED
  ${EndIf}
  DetailPrint "litwik installed: $INSTDIR; models in $Models"
SectionEnd

; --- uninstall -----------------------------------------------------------------------------------------------------
Function un.onInit
  !insertmacro TAKE_MUTEX
FunctionEnd

!macro UN_NOT_FINISHED what
  DetailPrint "uninstall not finished: ${what}; run the uninstaller again"
  MessageBox MB_OK|MB_ICONSTOP "uninstall not finished: ${what}; run the uninstaller again" /SD IDOK
  SetErrorLevel 1
  Abort
!macroend

Section "Uninstall"
  ${IfNot} ${FileExists} "$INSTDIR\${SETUP_FILE}"
  ${OrIf} ${FileExists} "$INSTDIR\${SETUP_FILE}\*.*"
    MessageBox MB_OK|MB_ICONSTOP "$INSTDIR holds no ${SETUP_FILE}: it is not litwik's, and nothing was removed" /SD IDOK
    SetErrorLevel 2
    Abort
  ${EndIf}

  ; done=0 before anything is deleted; litwik-setup.txt goes last, so a run cut off part way is found again
  Call un.ReadSetup
  StrCpy $Build $OldBuild
  StrCpy $SetupVersion $OldVersion
  StrCpy $Models $OldModels
  StrCpy $Done 0
  Call un.WriteSetup
  ${If} ${Errors}
    !insertmacro UN_NOT_FINISHED "$INSTDIR\${SETUP_FILE} could not be written"
  ${EndIf}

  Delete "$SMPROGRAMS\litwik.lnk"
  ReadRegStr $0 HKCU "Environment" "${ENV_NAME}"
  ${If} $0 == "$INSTDIR\python"
    DeleteRegValue HKCU "Environment" "${ENV_NAME}"
    SendMessage ${HWND_BROADCAST} ${WM_SETTINGCHANGE} 0 "STR:Environment" /TIMEOUT=5000
  ${EndIf}

  ; everything in the folder but litwik-setup.txt and the uninstaller, then those two, then the folder
  StrCpy $2 0
  ClearErrors
  FindFirst $0 $1 "$INSTDIR\*"
  ${DoUntil} $1 == ""
    ${If} $1 != "."
    ${AndIf} $1 != ".."
    ${AndIf} $1 != "${SETUP_FILE}"
    ${AndIf} $1 != "uninstall.exe"
      ClearErrors
      ${If} ${FileExists} "$INSTDIR\$1\*.*"
        RMDir /r "$INSTDIR\$1"
      ${Else}
        Delete "$INSTDIR\$1"
      ${EndIf}
      ${If} ${Errors}
        StrCpy $2 1
      ${EndIf}
    ${EndIf}
    FindNext $0 $1
  ${Loop}
  FindClose $0
  ${If} $2 = 1
    !insertmacro UN_NOT_FINISHED "$INSTDIR was not removed (is litwik running?)"
  ${EndIf}
  ClearErrors
  Delete "$INSTDIR\uninstall.exe"
  Delete "$INSTDIR\${SETUP_FILE}"
  RMDir "$INSTDIR"
  ${If} ${Errors}
    !insertmacro UN_NOT_FINISHED "$INSTDIR was not removed"
  ${EndIf}

  ReadRegStr $0 HKCU "${UNINSTALL_KEY}" "InstallLocation"
  ${If} $0 == ""
  ${OrIf} $0 == "$INSTDIR"
    DeleteRegKey HKCU "${UNINSTALL_KEY}"
  ${EndIf}
  DetailPrint "litwik uninstalled; the models folder, the wikis and .litwik stay"
SectionEnd
