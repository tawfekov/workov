; Uninstaller question: keep the Workov files or not. Tauri's uninstaller removes only the files it installed. The hub, projects and
; tickets are never deleted here, whatever the answer: "No" removes the app's settings and opens the data folder for the owner to clean.
; Silent and passive runs and updates skip the question and keep everything (unless /DELETEAPPDATA asks to remove the settings).
!include LogicLib.nsh

Var WvData
Var WvOpenData

; $WvData = WORKOV_HOME, else "root" in location.json, else <home>\Workov: the order the app uses
Function un.WvDataFolder
  Push $0
  Push $1
  Push $2
  ReadEnvStr $WvData "WORKOV_HOME"
  ${If} $WvData == ""
    ClearErrors
    FileOpen $0 "$PROFILE\.workov\location.json" r
    ${IfNot} ${Errors}
      StrCpy $1 ""
      ${Do}
        FileRead $0 $2
        ${If} ${Errors}
          ${ExitDo}
        ${EndIf}
        StrCpy $1 "$1$2"
      ${Loop}
      FileClose $0
      ; cut the text before the value of "root": the key, then the opening quote
      ${DoUntil} $1 == ""
        StrCpy $2 $1 6
        ${If} $2 == '"root"'
          StrCpy $1 $1 "" 6
          ${ExitDo}
        ${EndIf}
        StrCpy $1 $1 "" 1
      ${Loop}
      ${DoUntil} $1 == ""
        StrCpy $2 $1 1
        StrCpy $1 $1 "" 1
        ${If} $2 == '"'
          ${ExitDo}
        ${EndIf}
      ${Loop}
      ; copy up to the closing quote; "/" and "\\" both become "\"
      ${DoUntil} $1 == ""
        StrCpy $2 $1 1
        StrCpy $1 $1 "" 1
        ${If} $2 == '"'
          ${ExitDo}
        ${ElseIf} $2 == "\"
          StrCpy $2 $1 1
          StrCpy $1 $1 "" 1
        ${EndIf}
        ${If} $2 == "/"
          StrCpy $2 "\"
        ${EndIf}
        StrCpy $WvData "$WvData$2"
      ${Loop}
    ${EndIf}
  ${EndIf}
  ${If} $WvData == ""
    StrCpy $WvData "$PROFILE\Workov"
  ${EndIf}
  ClearErrors
  Pop $2
  Pop $1
  Pop $0
FunctionEnd

!macro NSIS_HOOK_PREUNINSTALL
  StrCpy $WvOpenData 0
  ${IfNot} ${Silent}
  ${AndIf} $PassiveMode <> 1
  ${AndIf} $UpdateMode <> 1
    Call un.WvDataFolder
    MessageBox MB_YESNOCANCEL|MB_ICONQUESTION "Keep your Workov files?$\r$\n$\r$\nHub, projects and tickets: $WvData$\r$\n$\r$\nYes: remove only the program. Your files and the app's settings stay, ready for the next install.$\r$\n$\r$\nNo: also remove the app's settings, then open this folder so you can delete what you no longer need. The uninstaller never deletes your projects itself." IDYES wv_keep IDNO wv_clean
    Abort "Nothing was removed."
    wv_clean:
      StrCpy $DeleteAppDataCheckboxState 1
      StrCpy $WvOpenData 1
      Goto wv_asked
    wv_keep:
      StrCpy $DeleteAppDataCheckboxState 0
    wv_asked:
  ${EndIf}
!macroend

!macro NSIS_HOOK_POSTUNINSTALL
  ${If} $WvOpenData = 1
  ${AndIf} ${FileExists} "$WvData\*.*"
    ExecShell "open" "$WvData"
  ${EndIf}
!macroend
