; Optional choice of the DATA folder (hub, projects, router, archive). Only the program goes into the install folder.
; A page after the install-folder page offers:  (1) the default, <home>\Workov   (2) a folder of your own.
; Choosing (2) writes %USERPROFILE%\.workov\location.json  {"root":"<folder>"}  (forward slashes). Choosing (1) never creates or
; overwrites that file, so a reinstall or an update keeps an earlier choice. Silent installs (/S) and auto-updates skip the page
; and never touch the file. The uninstaller never removes the data folder or the file. Nothing here moves existing folders.
!ifndef BUILD_UNINSTALLER
!include nsDialogs.nsh
!include LogicLib.nsh

Var WvDlg
Var WvRadioDefault
Var WvRadioCustom
Var WvPathBox
Var WvBrowse
Var WvExisting
Var WvUseCustom
Var WvPath

; text of the first "root" value in location.json, or "" (the file is a few short lines; no JSON library in NSIS)
Function WvReadRoot
  StrCpy $WvExisting ""
  FileOpen $0 "$PROFILE\.workov\location.json" r
  ${If} $0 == ""
    Return
  ${EndIf}
  StrCpy $1 ""
  ${Do}
    FileRead $0 $2
    ${If} ${Errors}
      ${Break}
    ${EndIf}
    StrCpy $1 "$1$2"
  ${Loop}
  FileClose $0
  StrLen $3 $1
  StrCpy $4 0
  ${While} $4 < $3
    StrCpy $5 $1 6 $4
    ${If} $5 == '"root"'
      IntOp $4 $4 + 6
      ; skip to the opening quote of the value
      ${While} $4 < $3
        StrCpy $5 $1 1 $4
        ${If} $5 == '"'
          ${Break}
        ${EndIf}
        IntOp $4 $4 + 1
      ${EndWhile}
      IntOp $4 $4 + 1
      StrCpy $6 ""
      ${While} $4 < $3
        StrCpy $5 $1 1 $4
        ${If} $5 == '"'
          ${Break}
        ${EndIf}
        ${If} $5 == "\"
          IntOp $4 $4 + 1
          StrCpy $5 $1 1 $4
        ${EndIf}
        StrCpy $6 "$6$5"
        IntOp $4 $4 + 1
      ${EndWhile}
      StrCpy $WvExisting $6
      Return
    ${EndIf}
    IntOp $4 $4 + 1
  ${EndWhile}
FunctionEnd

; $WvPath with every backslash turned into a forward slash (and no trailing slash)
Function WvSlashPath
  StrLen $3 $WvPath
  StrCpy $4 0
  StrCpy $6 ""
  ${While} $4 < $3
    StrCpy $5 $WvPath 1 $4
    ${If} $5 == "\"
      StrCpy $5 "/"
    ${EndIf}
    StrCpy $6 "$6$5"
    IntOp $4 $4 + 1
  ${EndWhile}
  ${While} $6 != ""
    StrCpy $5 $6 1 -1
    ${If} $5 == "/"
      StrCpy $6 $6 -1
    ${Else}
      ${Break}
    ${EndIf}
  ${EndWhile}
  StrCpy $WvPath $6
FunctionEnd

Function WvDataToggle
  ${NSD_GetState} $WvRadioCustom $0
  ${If} $0 == ${BST_CHECKED}
    EnableWindow $WvPathBox 1
    EnableWindow $WvBrowse 1
  ${Else}
    EnableWindow $WvPathBox 0
    EnableWindow $WvBrowse 0
  ${EndIf}
FunctionEnd

Function WvDataBrowse
  ${NSD_GetText} $WvPathBox $0
  nsDialogs::SelectFolderDialog "Choose the Workov data folder" "$0"
  Pop $0
  ${If} $0 != "error"
  ${AndIf} $0 != ""
    ${NSD_SetText} $WvPathBox $0
  ${EndIf}
FunctionEnd

Function WvDataPageCreate
  ${If} ${Silent}
    Abort
  ${EndIf}
  GetDlgItem $0 $HWNDPARENT 1037
  SendMessage $0 12 0 "STR:Where should $(^Name) keep its data?"
  GetDlgItem $0 $HWNDPARENT 1038
  SendMessage $0 12 0 "STR:The program goes into the install folder. Its data goes here."
  Call WvReadRoot
  nsDialogs::Create 1018
  Pop $WvDlg
  ${If} $WvDlg == error
    Abort
  ${EndIf}
  ${NSD_CreateLabel} 0 0 100% 30u "Only the program is installed in the install folder; the hub, projects and routers live in the data folder. Existing folders are not moved."
  Pop $0
  ${NSD_CreateRadioButton} 0 36u 100% 12u "Default: $PROFILE\Workov (hub and projects)"
  Pop $WvRadioDefault
  ${NSD_AddStyle} $WvRadioDefault ${WS_GROUP}
  ${NSD_OnClick} $WvRadioDefault WvDataToggle
  ${NSD_CreateRadioButton} 0 54u 100% 12u "Choose a folder..."
  Pop $WvRadioCustom
  ${NSD_OnClick} $WvRadioCustom WvDataToggle
  ${NSD_CreateDirRequest} 12u 72u 75% 12u "$WvExisting"
  Pop $WvPathBox
  ${NSD_CreateBrowseButton} 80% 71u 20% 14u "Browse..."
  Pop $WvBrowse
  ${NSD_OnClick} $WvBrowse WvDataBrowse
  ${If} $WvExisting == ""
    ${NSD_Check} $WvRadioDefault
  ${Else}
    ${NSD_Check} $WvRadioCustom
  ${EndIf}
  Call WvDataToggle
  nsDialogs::Show
FunctionEnd

Function WvDataPageLeave
  StrCpy $WvUseCustom 0
  ${NSD_GetState} $WvRadioCustom $0
  ${If} $0 == ${BST_CHECKED}
    ${NSD_GetText} $WvPathBox $WvPath
    ${If} $WvPath == ""
      MessageBox MB_OK|MB_ICONEXCLAMATION "Enter a folder, or pick the default."
      Abort
    ${EndIf}
    Call WvSlashPath
    ${If} $WvPath == ""
      MessageBox MB_OK|MB_ICONEXCLAMATION "Enter a folder, or pick the default."
      Abort
    ${EndIf}
    StrCpy $WvUseCustom 1
  ${EndIf}
FunctionEnd
!endif

!macro customPageAfterChangeDir
  Page custom WvDataPageCreate WvDataPageLeave
!macroend

!macro customInstall
  ${If} $WvUseCustom == 1
  ${AndIf} $WvPath != ""
    ; no change when the chosen folder is the one already saved (keeps any separate "hub"/"fleets" entries)
    StrCpy $7 "$WvExisting"
    StrCpy $8 $WvPath
    Push $WvPath
    StrCpy $WvPath $WvExisting
    Call WvSlashPath
    StrCpy $9 $WvPath
    Pop $WvPath
    ${If} $9 != $8
      CreateDirectory "$PROFILE\.workov"
      CreateDirectory "$WvPath"
      FileOpen $0 "$PROFILE\.workov\location.json" w
      FileWrite $0 '{"root": "$WvPath"}$\r$\n'
      FileClose $0
    ${EndIf}
  ${EndIf}
!macroend
