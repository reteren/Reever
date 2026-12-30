; Установщик Reever (NSIS, собирается tools/build_installer.py, без Tauri).
; Основа — шаблон tauri-bundler 2.11.3 в отрендеренном виде с вставками Reever (ищи «Reever:»):
; страница языковых моделей после выбора папки (models.nsh), её строки после языков.
; nsis_tauri_utils заменён: строки с именем программы — в lang/*.nsh, поиск и завершение
; процесса — tasklist/taskkill (utils.nsh), сравнение версий — ${VersionCompare}, запуск — Exec.
; Секция WebView2 убрана: интерфейс нативный.
;
; Задаются снаружи (/D): SRC — папка src-tauri, VERSION, VERSIONWITHBUILD, MAINBINARYSRCPATH,
; OUTFILE, ESTIMATEDSIZE (КБ).
!ifndef SRC | VERSION | VERSIONWITHBUILD | MAINBINARYSRCPATH | OUTFILE | ESTIMATEDSIZE
  !error "Собирайте через tools/build_installer.py: нужны /DSRC /DVERSION /DVERSIONWITHBUILD /DMAINBINARYSRCPATH /DOUTFILE /DESTIMATEDSIZE"
!endif
Unicode true
ManifestDPIAware true
; Add in `dpiAwareness` `PerMonitorV2` to manifest for Windows 10 1607+ (note this should not affect lower versions since they should be able to ignore this and pick up `dpiAware` `true` set by `ManifestDPIAware true`)
; Currently undocumented on NSIS's website but is in the Docs folder of source tree, see
; https://github.com/kichik/nsis/blob/5fc0b87b819a9eec006df4967d08e522ddd651c9/Docs/src/attributes.but#L286-L300
; https://github.com/tauri-apps/tauri/pull/10106
ManifestDPIAwareness PerMonitorV2

!if "lzma" == "none"
  SetCompress off
!else
  ; Set the compression algorithm. We default to LZMA.
  SetCompressor /SOLID "lzma"
!endif


!include MUI2.nsh
!include FileFunc.nsh
!include x64.nsh
!include WordFunc.nsh
!include "${SRC}\windows\utils.nsh"
!include "${SRC}\windows\FileAssociation.nsh"
!include "Win\COM.nsh"
!include "Win\Propkey.nsh"
!include "StrFunc.nsh"
${StrCase}
${StrLoc}

!include "${SRC}\windows\models.nsh"


!define MANUFACTURER "46psy4"
!define PRODUCTNAME "Reever"
!define HOMEPAGE ""
!define INSTALLMODE "currentUser"
!define LICENSE ""
!define INSTALLERICON ""
!define SIDEBARIMAGE "${SRC}\windows\art\sidebar.bmp"
!define HEADERIMAGE "${SRC}\windows\art\header.bmp"
!define UNINSTALLERICON ""
!define UNINSTALLERHEADERIMAGE ""
!define MAINBINARYNAME "reever"
!define BUNDLEID "com.troid.reever"
!define COPYRIGHT "© 46psy4"
!define ARCH "x64"
!define ALLOWDOWNGRADES "true"
!define DISPLAYLANGUAGESELECTOR "false"
!define UNINSTKEY "Software\Microsoft\Windows\CurrentVersion\Uninstall\${PRODUCTNAME}"
!define MANUKEY "Software\${MANUFACTURER}"
!define MANUPRODUCTKEY "${MANUKEY}\${PRODUCTNAME}"
!define UNINSTALLERSIGNCOMMAND ""
!define STARTMENUFOLDER ""

Var PassiveMode
Var UpdateMode
Var NoShortcutMode
Var WixMode
Var OldMainBinaryName
; Reever: установлена другая версия (обновление или откат). Тогда вместо выбора «удалить
; перед установкой» — своя страница обновления, папка не спрашивается, а старая версия
; тихо удаляет свои файлы в начале установки (ReeverRemoveOld). Автообновление программы
; (/UPDATE, update.rs) идёт прежним путём шаблона.
Var ReeverUpgrade
Var ReeverOldVersion
; 1 — страницы языков интерфейса и моделей пропускаются: обновление без галочки «изменить».
Var ReeverKeepPacks
Var ReeverChangeBox

Name "${PRODUCTNAME}"
BrandingText "${COPYRIGHT}"
OutFile "${OUTFILE}"

; We don't actually use this value as default install path,
; it's just for nsis to append the product name folder in the directory selector
; https://nsis.sourceforge.io/Reference/InstallDir
!define PLACEHOLDER_INSTALL_DIR "placeholder\${PRODUCTNAME}"
InstallDir "${PLACEHOLDER_INSTALL_DIR}"

VIProductVersion "${VERSIONWITHBUILD}"
VIAddVersionKey "ProductName" "${PRODUCTNAME}"
VIAddVersionKey "FileDescription" "${PRODUCTNAME}"
VIAddVersionKey "LegalCopyright" "${COPYRIGHT}"
VIAddVersionKey "FileVersion" "${VERSION}"
VIAddVersionKey "ProductVersion" "${VERSION}"

; Uninstaller signing command
!if "${UNINSTALLERSIGNCOMMAND}" != ""
  !uninstfinalize '${UNINSTALLERSIGNCOMMAND}'
!endif

; Handle install mode, `perUser`, `perMachine` or `both`
!if "${INSTALLMODE}" == "perMachine"
  RequestExecutionLevel admin
!endif

!if "${INSTALLMODE}" == "currentUser"
  RequestExecutionLevel user
!endif

!if "${INSTALLMODE}" == "both"
  !define MULTIUSER_MUI
  !define MULTIUSER_INSTALLMODE_INSTDIR "${PRODUCTNAME}"
  !define MULTIUSER_INSTALLMODE_COMMANDLINE
  !if "${ARCH}" == "x64"
    !define MULTIUSER_USE_PROGRAMFILES64
  !else if "${ARCH}" == "arm64"
    !define MULTIUSER_USE_PROGRAMFILES64
  !endif
  !define MULTIUSER_INSTALLMODE_DEFAULT_REGISTRY_KEY "${UNINSTKEY}"
  !define MULTIUSER_INSTALLMODE_DEFAULT_REGISTRY_VALUENAME "CurrentUser"
  !define MULTIUSER_INSTALLMODEPAGE_SHOWUSERNAME
  !define MULTIUSER_INSTALLMODE_FUNCTION RestorePreviousInstallLocation
  !define MULTIUSER_EXECUTIONLEVEL Highest
  !include MultiUser.nsh
!endif

; Installer icon
!if "${INSTALLERICON}" != ""
  !define MUI_ICON "${INSTALLERICON}"
!endif

; Installer sidebar image
!if "${SIDEBARIMAGE}" != ""
  !define MUI_WELCOMEFINISHPAGE_BITMAP "${SIDEBARIMAGE}"
!endif

; Enable header images for installer and uninstaller pages when either image is configured.
!if "${HEADERIMAGE}" != ""
  !define MUI_HEADERIMAGE
!else if "${UNINSTALLERHEADERIMAGE}" != ""
  !define MUI_HEADERIMAGE
!endif

; Installer header image
!if "${HEADERIMAGE}" != ""
  !define MUI_HEADERIMAGE_BITMAP "${HEADERIMAGE}"
!endif

; Uninstaller header image
!if "${UNINSTALLERHEADERIMAGE}" != ""
  !define MUI_HEADERIMAGE_UNBITMAP "${UNINSTALLERHEADERIMAGE}"
!endif

; Uninstaller icon
!if "${UNINSTALLERICON}" != ""
  !define MUI_UNICON "${UNINSTALLERICON}"
!endif

; Define registry key to store installer language
!define MUI_LANGDLL_REGISTRY_ROOT "HKCU"
!define MUI_LANGDLL_REGISTRY_KEY "${MANUPRODUCTKEY}"
!define MUI_LANGDLL_REGISTRY_VALUENAME "Installer Language"

; Installer pages, must be ordered as they appear
; 1. Welcome Page
; Reever: при обновлении первой идёт страница обновления.
!define MUI_PAGE_CUSTOMFUNCTION_PRE ReeverSkipIfUpgrade
!define MUI_PAGE_CUSTOMFUNCTION_SHOW ReeverDarkPage
!insertmacro MUI_PAGE_WELCOME

; 2. License Page (if defined)
!if "${LICENSE}" != ""
  !define MUI_PAGE_CUSTOMFUNCTION_PRE SkipIfPassive
  !insertmacro MUI_PAGE_LICENSE "${LICENSE}"
!endif

; 3. Install mode (if it is set to `both`)
!if "${INSTALLMODE}" == "both"
  !define MUI_PAGE_CUSTOMFUNCTION_PRE SkipIfPassive
  !insertmacro MULTIUSER_PAGE_INSTALLMODE
!endif

; 4. Custom page to ask user if he wants to reinstall/uninstall
;    only if a previous installation was detected
Var ReinstallPageCheck
Page custom PageReinstall PageLeaveReinstall
Function PageReinstall
  ; Uninstall previous WiX installation if exists.
  ;
  ; A WiX installer stores the installation info in registry
  ; using a UUID and so we have to loop through all keys under
  ; `HKLM\SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall`
  ; and check if `DisplayName` and `Publisher` keys match ${PRODUCTNAME} and ${MANUFACTURER}
  ;
  ; This has a potential issue that there maybe another installation that matches
  ; our ${PRODUCTNAME} and ${MANUFACTURER} but wasn't installed by our WiX installer,
  ; however, this should be fine since the user will have to confirm the uninstallation
  ; and they can chose to abort it if doesn't make sense.
  StrCpy $0 0
  wix_loop:
    EnumRegKey $1 HKLM "SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall" $0
    StrCmp $1 "" wix_loop_done ; Exit loop if there is no more keys to loop on
    IntOp $0 $0 + 1
    ReadRegStr $R0 HKLM "SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\$1" "DisplayName"
    ReadRegStr $R1 HKLM "SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\$1" "Publisher"
    StrCmp "$R0$R1" "${PRODUCTNAME}${MANUFACTURER}" 0 wix_loop
    ReadRegStr $R0 HKLM "SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\$1" "UninstallString"
    ${StrCase} $R1 $R0 "L"
    ${StrLoc} $R0 $R1 "msiexec" ">"
    StrCmp $R0 0 0 wix_loop_done
    StrCpy $WixMode 1
    StrCpy $R6 "SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\$1"
    Goto compare_version
  wix_loop_done:

  ; Check if there is an existing installation, if not, abort the reinstall page
  ReadRegStr $R0 SHCTX "${UNINSTKEY}" ""
  ReadRegStr $R1 SHCTX "${UNINSTKEY}" "UninstallString"
  ${IfThen} "$R0$R1" == "" ${|} Abort ${|}

  ; Compare this installar version with the existing installation
  ; and modify the messages presented to the user accordingly
  compare_version:
  ; Reever: с WiX-установкой — прежний путь шаблона (страница и удаление через msiexec).
  ${IfThen} $WixMode = 1 ${|} StrCpy $ReeverUpgrade 0 ${|}
  ${IfThen} $WixMode = 1 ${|} StrCpy $ReeverKeepPacks 0 ${|}
  StrCpy $R4 "$(older)"
  ${If} $WixMode = 1
    ReadRegStr $R0 HKLM "$R6" "DisplayVersion"
  ${Else}
    ReadRegStr $R0 SHCTX "${UNINSTKEY}" "DisplayVersion"
  ${EndIf}
  ${IfThen} $R0 == "" ${|} StrCpy $R4 "$(unknown)" ${|}

  ; Reever: ${VersionCompare} вместо nsis_tauri_utils::SemverCompare — 0 равны, 1 ставим новее,
  ; 2 установлена новее; приводим к 0 / 1 / -1, как ждёт код ниже. Неизвестная версия — как старая.
  ${If} $R0 == ""
    StrCpy $R0 1
  ${Else}
    ${VersionCompare} "${VERSION}" $R0 $R0
    ${IfThen} $R0 = 2 ${|} StrCpy $R0 -1 ${|}
  ${EndIf}
  ; Reever: обновление и откат — страница обновления вместо выбора «удалить сначала».
  ${If} $ReeverUpgrade = 1
    ${IfThen} $PassiveMode = 1 ${|} Abort ${|}
    Call ReeverUpdatePage
    Return
  ${EndIf}
  ; Reinstalling the same version
  ${If} $R0 = 0
    StrCpy $R1 "$(alreadyInstalledLong)"
    StrCpy $R2 "$(addOrReinstall)"
    StrCpy $R3 "$(uninstallApp)"
    !insertmacro MUI_HEADER_TEXT "$(alreadyInstalled)" "$(chooseMaintenanceOption)"
  ; Upgrading
  ${ElseIf} $R0 = 1
    StrCpy $R1 "$(olderOrUnknownVersionInstalled)"
    StrCpy $R2 "$(uninstallBeforeInstalling)"
    StrCpy $R3 "$(dontUninstall)"
    !insertmacro MUI_HEADER_TEXT "$(alreadyInstalled)" "$(choowHowToInstall)"
  ; Downgrading
  ${ElseIf} $R0 = -1
    StrCpy $R1 "$(newerVersionInstalled)"
    StrCpy $R2 "$(uninstallBeforeInstalling)"
    !if "${ALLOWDOWNGRADES}" == "true"
      StrCpy $R3 "$(dontUninstall)"
    !else
      StrCpy $R3 "$(dontUninstallDowngrade)"
    !endif
    !insertmacro MUI_HEADER_TEXT "$(alreadyInstalled)" "$(choowHowToInstall)"
  ${Else}
    Abort
  ${EndIf}

  ; Skip showing the page if passive
  ;
  ; Note that we don't call this earlier at the begining
  ; of this function because we need to populate some variables
  ; related to current installed version if detected and whether
  ; we are downgrading or not.
  ${If} $PassiveMode = 1
    Call PageLeaveReinstall
  ${Else}
    nsDialogs::Create 1018
    Pop $R4
    ${IfThen} $(^RTL) = 1 ${|} nsDialogs::SetRTL $(^RTL) ${|}

    ${NSD_CreateLabel} 0 0 100% 24u $R1
    Pop $R1

    ${NSD_CreateRadioButton} 30u 50u -30u 8u $R2
    Pop $R2
    ${NSD_OnClick} $R2 PageReinstallUpdateSelection

    ${NSD_CreateRadioButton} 30u 70u -30u 8u $R3
    Pop $R3
    ; Disable this radio button if downgrading and downgrades are disabled
    !if "${ALLOWDOWNGRADES}" == "false"
      ${IfThen} $R0 = -1 ${|} EnableWindow $R3 0 ${|}
    !endif
    ${NSD_OnClick} $R3 PageReinstallUpdateSelection

    ; Check the first radio button if this the first time
    ; we enter this page or if the second button wasn't
    ; selected the last time we were on this page
    ${If} $ReinstallPageCheck <> 2
      SendMessage $R2 ${BM_SETCHECK} ${BST_CHECKED} 0
    ${Else}
      SendMessage $R3 ${BM_SETCHECK} ${BST_CHECKED} 0
    ${EndIf}

    ${NSD_SetFocus} $R2
    Push $R4
    Call ReeverDarkDialog
    nsDialogs::Show
  ${EndIf}
FunctionEnd
Function PageReinstallUpdateSelection
  ${NSD_GetState} $R2 $R1
  ${If} $R1 == ${BST_CHECKED}
    StrCpy $ReinstallPageCheck 1
  ${Else}
    StrCpy $ReinstallPageCheck 2
  ${EndIf}
FunctionEnd
Function PageLeaveReinstall
  ; Reever: со страницы обновления — только галочка «изменить языки и модели»; старую
  ; версию удалит секция установки.
  ${If} $ReeverUpgrade = 1
    ${NSD_GetState} $ReeverChangeBox $0
    ${If} $0 = ${BST_CHECKED}
      StrCpy $ReeverKeepPacks 0
    ${Else}
      StrCpy $ReeverKeepPacks 1
    ${EndIf}
    Return
  ${EndIf}
  ${NSD_GetState} $R2 $R1

  ; If migrating from Wix, always uninstall
  ${If} $WixMode = 1
    Goto reinst_uninstall
  ${EndIf}

  ; In update mode, always proceeds without uninstalling
  ${If} $UpdateMode = 1
    Goto reinst_done
  ${EndIf}

  ; $R0 holds whether same(0)/upgrading(1)/downgrading(-1) version
  ; $R1 holds the radio buttons state:
  ;   1 => first choice was selected
  ;   0 => second choice was selected
  ${If} $R0 = 0 ; Same version, proceed
    ${If} $R1 = 1              ; User chose to add/reinstall
      Goto reinst_done
    ${Else}                    ; User chose to uninstall
      Goto reinst_uninstall
    ${EndIf}
  ${ElseIf} $R0 = 1 ; Upgrading
    ${If} $R1 = 1              ; User chose to uninstall
      Goto reinst_uninstall
    ${Else}
      Goto reinst_done         ; User chose NOT to uninstall
    ${EndIf}
  ${ElseIf} $R0 = -1 ; Downgrading
    ${If} $R1 = 1              ; User chose to uninstall
      Goto reinst_uninstall
    ${Else}
      Goto reinst_done         ; User chose NOT to uninstall
    ${EndIf}
  ${EndIf}

  reinst_uninstall:
    HideWindow
    ClearErrors

    ${If} $WixMode = 1
      ReadRegStr $R1 HKLM "$R6" "UninstallString"
      ExecWait '$R1' $0
    ${Else}
      ReadRegStr $4 SHCTX "${MANUPRODUCTKEY}" ""
      ${IfThen} $4 == "" ${|} ReadRegStr $4 SHCTX "${REEVER_LEGACY_PRODUCTKEY}" "" ${|}
      ReadRegStr $R1 SHCTX "${UNINSTKEY}" "UninstallString"
      ${IfThen} $UpdateMode = 1 ${|} StrCpy $R1 "$R1 /UPDATE" ${|} ; append /UPDATE
      ; Reever: при обновлении и откате установка продолжится, поэтому старый деинсталлятор
      ; запускается как при обновлении — иначе он открепляет Reever от панели задач и «Пуска»
      ; и удаляет ярлыки, ведь думает, что программу удаляют совсем.
      ${IfThen} $R0 <> 0 ${|} StrCpy $R1 "$R1 /UPDATE" ${|}
      ${IfThen} $PassiveMode = 1 ${|} StrCpy $R1 "$R1 /P" ${|} ; append /P
      StrCpy $R1 "$R1 _?=$4" ; append uninstall directory
      ExecWait '$R1' $0
    ${EndIf}

    BringToFront

    ${IfThen} ${Errors} ${|} StrCpy $0 2 ${|} ; ExecWait failed, set fake exit code

    ${If} $0 <> 0
    ${OrIf} ${FileExists} "$INSTDIR\${MAINBINARYNAME}.exe"
      ; User cancelled wix uninstaller? return to select un/reinstall page
      ${If} $WixMode = 1
      ${AndIf} $0 = 1602
        Abort
      ${EndIf}

      ; User cancelled NSIS uninstaller? return to select un/reinstall page
      ${If} $0 = 1
        Abort
      ${EndIf}

      ; Other erros? show generic error message and return to select un/reinstall page
      MessageBox MB_ICONEXCLAMATION "$(unableToUninstall)"
      Abort
    ${EndIf}
  reinst_done:
FunctionEnd

; 5. Choose install directory page
; Reever: при обновлении папка уже выбрана.
!define MUI_PAGE_CUSTOMFUNCTION_PRE ReeverSkipIfUpgrade
!define MUI_PAGE_CUSTOMFUNCTION_SHOW ReeverDarkPage
!insertmacro MUI_PAGE_DIRECTORY

; Reever: языковые модели — галочки, скачивание после копирования файлов (models.nsh).
!insertmacro REEVER_MODELS_PAGE

; 6. Start menu shortcut page
Var AppStartMenuFolder
!if "${STARTMENUFOLDER}" != ""
  !define MUI_PAGE_CUSTOMFUNCTION_PRE SkipIfPassive
  !define MUI_STARTMENUPAGE_DEFAULTFOLDER "${STARTMENUFOLDER}"
!else
  !define MUI_PAGE_CUSTOMFUNCTION_PRE Skip
!endif
!insertmacro MUI_PAGE_STARTMENU Application $AppStartMenuFolder

; 7. Installation page
!define MUI_PAGE_CUSTOMFUNCTION_SHOW ReeverDarkPage
!insertmacro MUI_PAGE_INSTFILES

; 8. Finish page
;
; Don't auto jump to finish page after installation page,
; because the installation page has useful info that can be used debug any issues with the installer.
!define MUI_FINISHPAGE_NOAUTOCLOSE
; Use show readme button in the finish page as a button create a desktop shortcut
!define MUI_FINISHPAGE_SHOWREADME
!define MUI_FINISHPAGE_SHOWREADME_TEXT "$(createDesktop)"
!define MUI_FINISHPAGE_SHOWREADME_FUNCTION CreateOrUpdateDesktopShortcut
; Show run app after installation.
!define MUI_FINISHPAGE_RUN
!define MUI_FINISHPAGE_RUN_FUNCTION RunMainBinary
!define MUI_PAGE_CUSTOMFUNCTION_PRE SkipIfPassive
!define MUI_PAGE_CUSTOMFUNCTION_SHOW ReeverFinishShow
!insertmacro MUI_PAGE_FINISH

Function RunMainBinary
  Exec '"$INSTDIR\${MAINBINARYNAME}.exe"'
FunctionEnd

; Uninstaller Pages
; 1. Confirm uninstall page
Var DeleteAppDataCheckbox
Var DeleteAppDataCheckboxState
!define /ifndef WS_EX_LAYOUTRTL         0x00400000
!define MUI_PAGE_CUSTOMFUNCTION_SHOW un.ConfirmShow
Function un.ConfirmShow ; Add add a `Delete app data` check box
  ; $1 inner dialog HWND
  ; $2 window DPI
  ; $3 style
  ; $4 x
  ; $5 y
  ; $6 width
  ; $7 height
  FindWindow $1 "#32770" "" $HWNDPARENT ; Find inner dialog
  System::Call "user32::GetDpiForWindow(p r1) i .r2"
  ${If} $(^RTL) = 1
    StrCpy $3 "${__NSD_CheckBox_EXSTYLE} | ${WS_EX_LAYOUTRTL}"
    IntOp $4 50 * $2
  ${Else}
    StrCpy $3 "${__NSD_CheckBox_EXSTYLE}"
    IntOp $4 0 * $2
  ${EndIf}
  IntOp $5 100 * $2
  IntOp $6 400 * $2
  IntOp $7 25 * $2
  IntOp $4 $4 / 96
  IntOp $5 $5 / 96
  IntOp $6 $6 / 96
  IntOp $7 $7 / 96
  System::Call 'user32::CreateWindowEx(i r3, w "${__NSD_CheckBox_CLASS}", w "$(deleteAppData)", i ${__NSD_CheckBox_STYLE}, i r4, i r5, i r6, i r7, p r1, i0, i0, i0) i .s'
  Pop $DeleteAppDataCheckbox
  SendMessage $HWNDPARENT ${WM_GETFONT} 0 0 $1
  SendMessage $DeleteAppDataCheckbox ${WM_SETFONT} $1 1
  Call un.ReeverDarkPage
FunctionEnd
!define MUI_PAGE_CUSTOMFUNCTION_LEAVE un.ConfirmLeave
Function un.ConfirmLeave
  SendMessage $DeleteAppDataCheckbox ${BM_GETCHECK} 0 0 $DeleteAppDataCheckboxState
FunctionEnd
!define MUI_PAGE_CUSTOMFUNCTION_PRE un.SkipIfPassive
!insertmacro MUI_UNPAGE_CONFIRM

; 2. Uninstalling Page
!define MUI_PAGE_CUSTOMFUNCTION_SHOW un.ReeverDarkPage
!insertmacro MUI_UNPAGE_INSTFILES

;Languages
!insertmacro MUI_LANGUAGE "English"
!insertmacro MUI_LANGUAGE "Russian"
!insertmacro MUI_LANGUAGE "German"
!insertmacro MUI_LANGUAGE "French"
!insertmacro MUI_LANGUAGE "Spanish"
!insertmacro MUI_LANGUAGE "Italian"
!insertmacro MUI_LANGUAGE "PortugueseBR"
!insertmacro MUI_LANGUAGE "SimpChinese"
!insertmacro MUI_LANGUAGE "Japanese"
!insertmacro MUI_LANGUAGE "Arabic"
!insertmacro MUI_LANGUAGE "Bulgarian"
!insertmacro MUI_LANGUAGE "Croatian"
!insertmacro MUI_LANGUAGE "Czech"
!insertmacro MUI_LANGUAGE "Danish"
!insertmacro MUI_LANGUAGE "Dutch"
!insertmacro MUI_LANGUAGE "Estonian"
!insertmacro MUI_LANGUAGE "Finnish"
!insertmacro MUI_LANGUAGE "Greek"
!insertmacro MUI_LANGUAGE "Hungarian"
!insertmacro MUI_LANGUAGE "Latvian"
!insertmacro MUI_LANGUAGE "Lithuanian"
!insertmacro MUI_LANGUAGE "Polish"
!insertmacro MUI_LANGUAGE "Romanian"
!insertmacro MUI_LANGUAGE "Slovak"
!insertmacro MUI_LANGUAGE "Slovenian"
!insertmacro MUI_LANGUAGE "Swedish"
!insertmacro MUI_LANGUAGE "Ukrainian"
!insertmacro MUI_LANGUAGE "Korean"
!insertmacro MUI_LANGUAGE "TradChinese"
!insertmacro MUI_RESERVEFILE_LANGDLL
  !include "${SRC}\windows\lang\English.nsh"
  !include "${SRC}\windows\lang\Russian.nsh"
  !include "${SRC}\windows\lang\German.nsh"
  !include "${SRC}\windows\lang\French.nsh"
  !include "${SRC}\windows\lang\Spanish.nsh"
  !include "${SRC}\windows\lang\Italian.nsh"
  !include "${SRC}\windows\lang\PortugueseBR.nsh"
  !include "${SRC}\windows\lang\SimpChinese.nsh"
  !include "${SRC}\windows\lang\Japanese.nsh"
  !include "${SRC}\windows\lang\Arabic.nsh"
  !include "${SRC}\windows\lang\Bulgarian.nsh"
  !include "${SRC}\windows\lang\Croatian.nsh"
  !include "${SRC}\windows\lang\Czech.nsh"
  !include "${SRC}\windows\lang\Danish.nsh"
  !include "${SRC}\windows\lang\Dutch.nsh"
  !include "${SRC}\windows\lang\Estonian.nsh"
  !include "${SRC}\windows\lang\Finnish.nsh"
  !include "${SRC}\windows\lang\Greek.nsh"
  !include "${SRC}\windows\lang\Hungarian.nsh"
  !include "${SRC}\windows\lang\Latvian.nsh"
  !include "${SRC}\windows\lang\Lithuanian.nsh"
  !include "${SRC}\windows\lang\Polish.nsh"
  !include "${SRC}\windows\lang\Romanian.nsh"
  !include "${SRC}\windows\lang\Slovak.nsh"
  !include "${SRC}\windows\lang\Slovenian.nsh"
  !include "${SRC}\windows\lang\Swedish.nsh"
  !include "${SRC}\windows\lang\Ukrainian.nsh"
  !include "${SRC}\windows\lang\Korean.nsh"
  !include "${SRC}\windows\lang\TradChinese.nsh"
; Reever: строки страницы языковых моделей.
!insertmacro REEVER_MODELS_STRINGS

Function .onInit
  ${GetOptions} $CMDLINE "/P" $PassiveMode
  ${IfNot} ${Errors}
    StrCpy $PassiveMode 1
  ${EndIf}

  ${GetOptions} $CMDLINE "/NS" $NoShortcutMode
  ${IfNot} ${Errors}
    StrCpy $NoShortcutMode 1
  ${EndIf}

  ${GetOptions} $CMDLINE "/UPDATE" $UpdateMode
  ${IfNot} ${Errors}
    StrCpy $UpdateMode 1
  ${EndIf}

  !if "${DISPLAYLANGUAGESELECTOR}" == "true"
    !insertmacro MUI_LANGDLL_DISPLAY
  !endif

  !insertmacro SetContext

  ${If} $INSTDIR == "${PLACEHOLDER_INSTALL_DIR}"
    ; Set default install location
    !if "${INSTALLMODE}" == "perMachine"
      ${If} ${RunningX64}
        !if "${ARCH}" == "x64"
          StrCpy $INSTDIR "$PROGRAMFILES64\${PRODUCTNAME}"
        !else if "${ARCH}" == "arm64"
          StrCpy $INSTDIR "$PROGRAMFILES64\${PRODUCTNAME}"
        !else
          StrCpy $INSTDIR "$PROGRAMFILES\${PRODUCTNAME}"
        !endif
      ${Else}
        StrCpy $INSTDIR "$PROGRAMFILES\${PRODUCTNAME}"
      ${EndIf}
    !else if "${INSTALLMODE}" == "currentUser"
      StrCpy $INSTDIR "$LOCALAPPDATA\${PRODUCTNAME}"
    !endif

    Call RestorePreviousInstallLocation
  ${EndIf}

  Call ReeverDetectUpgrade


  !if "${INSTALLMODE}" == "both"
    !insertmacro MULTIUSER_INIT
  !endif
FunctionEnd


Section EarlyChecks
  ; Abort silent installer if downgrades is disabled
  !if "${ALLOWDOWNGRADES}" == "false"
  ${If} ${Silent}
    ; If downgrading
    ${If} $R0 = -1
      System::Call 'kernel32::AttachConsole(i -1)i.r0'
      ${If} $0 <> 0
        System::Call 'kernel32::GetStdHandle(i -11)i.r0'
        System::call 'kernel32::SetConsoleTextAttribute(i r0, i 0x0004)' ; set red color
        FileWrite $0 "$(silentDowngrades)"
      ${EndIf}
      Abort
    ${EndIf}
  ${EndIf}
  !endif

SectionEnd

Section Install
  ; Reever: обновление — Reever закрывается без вопроса (об этом сказала страница
  ; обновления), затем старая версия удаляет свои файлы.
  ${If} $ReeverUpgrade = 1
    !insertmacro ReeverKillProcess "${MAINBINARYNAME}.exe"
    ${IfThen} $R0 = 0 ${|} Sleep 500 ${|}
    Call ReeverRemoveOld
  ${EndIf}

  SetOutPath $INSTDIR

  !ifmacrodef NSIS_HOOK_PREINSTALL
    !insertmacro NSIS_HOOK_PREINSTALL
  !endif

  !insertmacro CheckIfAppIsRunning "${MAINBINARYNAME}.exe" "${PRODUCTNAME}"

  ; Copy main executable
  File "${MAINBINARYSRCPATH}"

  ; Copy resources
    CreateDirectory "$INSTDIR\resources\model\sherpa-onnx-nemo-parakeet_tdt_transducer_110m-en-36000-int8"
    CreateDirectory "$INSTDIR\resources\model"
    CreateDirectory "$INSTDIR\resources\wake"
    CreateDirectory "$INSTDIR\resources\sounds\classic"
    CreateDirectory "$INSTDIR\resources"
    File /a "/oname=resources\actions.json" "${SRC}\resources\actions.json"
    File /a "/oname=resources\aliases.json" "${SRC}\resources\aliases.json"
    File /a "/oname=resources\anglicisms.tsv" "${SRC}\resources\anglicisms.tsv"
    File /a "/oname=resources\model\sherpa-onnx-nemo-parakeet_tdt_transducer_110m-en-36000-int8\decoder.int8.onnx" "${SRC}\resources\model\sherpa-onnx-nemo-parakeet_tdt_transducer_110m-en-36000-int8\decoder.int8.onnx"
    File /a "/oname=resources\model\sherpa-onnx-nemo-parakeet_tdt_transducer_110m-en-36000-int8\encoder.int8.onnx" "${SRC}\resources\model\sherpa-onnx-nemo-parakeet_tdt_transducer_110m-en-36000-int8\encoder.int8.onnx"
    File /a "/oname=resources\model\sherpa-onnx-nemo-parakeet_tdt_transducer_110m-en-36000-int8\joiner.int8.onnx" "${SRC}\resources\model\sherpa-onnx-nemo-parakeet_tdt_transducer_110m-en-36000-int8\joiner.int8.onnx"
    File /a "/oname=resources\model\sherpa-onnx-nemo-parakeet_tdt_transducer_110m-en-36000-int8\tokens.txt" "${SRC}\resources\model\sherpa-onnx-nemo-parakeet_tdt_transducer_110m-en-36000-int8\tokens.txt"
    File /a "/oname=resources\model\silero_vad.onnx" "${SRC}\resources\model\silero_vad.onnx"
    File /a "/oname=resources\settings.json" "${SRC}\resources\settings.json"
    File /a "/oname=resources\sounds\classic\error.wav" "${SRC}\resources\sounds\classic\error.wav"
    File /a "/oname=resources\sounds\classic\received.wav" "${SRC}\resources\sounds\classic\received.wav"
    File /a "/oname=resources\sounds\classic\start.wav" "${SRC}\resources\sounds\classic\start.wav"
    File /a "/oname=resources\sounds\classic\success.wav" "${SRC}\resources\sounds\classic\success.wav"
    File /a "/oname=resources\wake\river-ru-en-one.bank" "${SRC}\resources\wake\river-ru-en-one.bank"
    File /a "/oname=resources\wake\river-ru-en.bank" "${SRC}\resources\wake\river-ru-en.bank"
    File /a "/oname=resources\wake\river-ru-en-one.bin" "${SRC}\resources\wake\river-ru-en-one.bin"
    File /a "/oname=resources\wake\river-ru-en.bin" "${SRC}\resources\wake\river-ru-en.bin"
    File /a "/oname=resources\wake\river.bank" "${SRC}\resources\wake\river.bank"
    File /a "/oname=resources\wake\river.bin" "${SRC}\resources\wake\river.bin"
    File /a "/oname=resources\wake\verify-ru-en.bin" "${SRC}\resources\wake\verify-ru-en.bin"
    File /a "/oname=resources\wallpaper.png" "${SRC}\resources\wallpaper.png"

  ; Copy external binaries

  ; Create file associations

  ; Register deep links

  ; Create uninstaller
  WriteUninstaller "$INSTDIR\uninstall.exe"

  ; Save $INSTDIR in registry for future installations
  WriteRegStr SHCTX "${MANUPRODUCTKEY}" "" $INSTDIR

  !if "${INSTALLMODE}" == "both"
    ; Save install mode to be selected by default for the next installation such as updating
    ; or when uninstalling
    WriteRegStr SHCTX "${UNINSTKEY}" $MultiUser.InstallMode 1
  !endif

  ; Remove old main binary if it doesn't match new main binary name
  ReadRegStr $OldMainBinaryName SHCTX "${UNINSTKEY}" "MainBinaryName"
  ${If} $OldMainBinaryName != ""
  ${AndIf} $OldMainBinaryName != "${MAINBINARYNAME}.exe"
    Delete "$INSTDIR\$OldMainBinaryName"
  ${EndIf}

  ; Save current MAINBINARYNAME for future updates
  WriteRegStr SHCTX "${UNINSTKEY}" "MainBinaryName" "${MAINBINARYNAME}.exe"

  ; Registry information for add/remove programs
  WriteRegStr SHCTX "${UNINSTKEY}" "DisplayName" "${PRODUCTNAME}"
  WriteRegStr SHCTX "${UNINSTKEY}" "DisplayIcon" "$\"$INSTDIR\${MAINBINARYNAME}.exe$\""
  WriteRegStr SHCTX "${UNINSTKEY}" "DisplayVersion" "${VERSION}"
  WriteRegStr SHCTX "${UNINSTKEY}" "Publisher" "${MANUFACTURER}"
  WriteRegStr SHCTX "${UNINSTKEY}" "InstallLocation" "$\"$INSTDIR$\""
  WriteRegStr SHCTX "${UNINSTKEY}" "UninstallString" "$\"$INSTDIR\uninstall.exe$\""
  WriteRegDWORD SHCTX "${UNINSTKEY}" "NoModify" "1"
  WriteRegDWORD SHCTX "${UNINSTKEY}" "NoRepair" "1"

  ${GetSize} "$INSTDIR" "/M=uninstall.exe /S=0K /G=0" $0 $1 $2
  IntOp $0 $0 + ${ESTIMATEDSIZE}
  IntFmt $0 "0x%08X" $0
  WriteRegDWORD SHCTX "${UNINSTKEY}" "EstimatedSize" "$0"

  !if "${HOMEPAGE}" != ""
    WriteRegStr SHCTX "${UNINSTKEY}" "URLInfoAbout" "${HOMEPAGE}"
    WriteRegStr SHCTX "${UNINSTKEY}" "URLUpdateInfo" "${HOMEPAGE}"
    WriteRegStr SHCTX "${UNINSTKEY}" "HelpLink" "${HOMEPAGE}"
  !endif

  ; Create start menu shortcut
  !insertmacro MUI_STARTMENU_WRITE_BEGIN Application
    Call CreateOrUpdateStartMenuShortcut
  !insertmacro MUI_STARTMENU_WRITE_END

  ; Create desktop shortcut for silent and passive installers
  ; because finish page will be skipped
  ${If} $PassiveMode = 1
  ${OrIf} ${Silent}
    Call CreateOrUpdateDesktopShortcut
  ${EndIf}

  !ifmacrodef NSIS_HOOK_POSTINSTALL
    !insertmacro NSIS_HOOK_POSTINSTALL
  !endif

  ; Auto close this page for passive mode
  ; Reever: и при обновлении — журнал установки там никто не читает, сразу к «Готово».
  ${If} $PassiveMode = 1
  ${OrIf} $ReeverUpgrade = 1
    SetAutoClose true
  ${EndIf}
SectionEnd

Function .onInstSuccess
  ; Check for `/R` flag only in silent and passive installers because
  ; GUI installer has a toggle for the user to (re)start the app
  ${If} $PassiveMode = 1
  ${OrIf} ${Silent}
    ${GetOptions} $CMDLINE "/R" $R0
    ${IfNot} ${Errors}
      ${GetOptions} $CMDLINE "/ARGS" $R0
      Exec '"$INSTDIR\${MAINBINARYNAME}.exe" $R0'
    ${EndIf}
  ${EndIf}
FunctionEnd

Function un.onInit
  !insertmacro SetContext

  !if "${INSTALLMODE}" == "both"
    !insertmacro MULTIUSER_UNINIT
  !endif

  !insertmacro MUI_UNGETLANGUAGE

  ${GetOptions} $CMDLINE "/P" $PassiveMode
  ${IfNot} ${Errors}
    StrCpy $PassiveMode 1
  ${EndIf}

  ${GetOptions} $CMDLINE "/UPDATE" $UpdateMode
  ${IfNot} ${Errors}
    StrCpy $UpdateMode 1
  ${EndIf}
FunctionEnd

Section Uninstall

  !ifmacrodef NSIS_HOOK_PREUNINSTALL
    !insertmacro NSIS_HOOK_PREUNINSTALL
  !endif

  !insertmacro CheckIfAppIsRunning "${MAINBINARYNAME}.exe" "${PRODUCTNAME}"

  ; Delete the app directory and its content from disk
  ; Copy main executable
  Delete "$INSTDIR\${MAINBINARYNAME}.exe"

  ; Delete resources
    Delete "$INSTDIR\resources\actions.json"
    Delete "$INSTDIR\resources\aliases.json"
    Delete "$INSTDIR\resources\anglicisms.tsv"
    Delete "$INSTDIR\resources\model\sherpa-onnx-nemo-parakeet_tdt_transducer_110m-en-36000-int8\decoder.int8.onnx"
    Delete "$INSTDIR\resources\model\sherpa-onnx-nemo-parakeet_tdt_transducer_110m-en-36000-int8\encoder.int8.onnx"
    Delete "$INSTDIR\resources\model\sherpa-onnx-nemo-parakeet_tdt_transducer_110m-en-36000-int8\joiner.int8.onnx"
    Delete "$INSTDIR\resources\model\sherpa-onnx-nemo-parakeet_tdt_transducer_110m-en-36000-int8\tokens.txt"
    Delete "$INSTDIR\resources\model\silero_vad.onnx"
    Delete "$INSTDIR\resources\settings.json"
    Delete "$INSTDIR\resources\sounds\classic\error.wav"
    Delete "$INSTDIR\resources\sounds\classic\received.wav"
    Delete "$INSTDIR\resources\sounds\classic\start.wav"
    Delete "$INSTDIR\resources\sounds\classic\success.wav"
    Delete "$INSTDIR\resources\wake\river-ru-en-one.bank"
    Delete "$INSTDIR\resources\wake\river-ru-en.bank"
    Delete "$INSTDIR\resources\wake\river-ru-en-one.bin"
    Delete "$INSTDIR\resources\wake\river-ru-en.bin"
    Delete "$INSTDIR\resources\wake\river.bank"
    Delete "$INSTDIR\resources\wake\river.bin"
    Delete "$INSTDIR\resources\wake\verify-ru-en.bin"
    Delete "$INSTDIR\resources\wallpaper.png"

  ; Delete external binaries

  ; Delete app associations

  ; Delete deep links


  ; Delete uninstaller
  Delete "$INSTDIR\uninstall.exe"

  RMDir /REBOOTOK "$INSTDIR\resources\model\sherpa-onnx-nemo-parakeet_tdt_transducer_110m-en-36000-int8"
  RMDir /REBOOTOK "$INSTDIR\resources\sounds\classic"
  RMDir /REBOOTOK "$INSTDIR\resources\model"
  RMDir /REBOOTOK "$INSTDIR\resources\sounds"
  RMDir /REBOOTOK "$INSTDIR\resources\wake"
  RMDir /REBOOTOK "$INSTDIR\resources"
  RMDir "$INSTDIR"

  ; Remove shortcuts if not updating
  ${If} $UpdateMode <> 1
    !insertmacro DeleteAppUserModelId

    ; Remove start menu shortcut
    !insertmacro MUI_STARTMENU_GETFOLDER Application $AppStartMenuFolder
    !insertmacro IsShortcutTarget "$SMPROGRAMS\$AppStartMenuFolder\${PRODUCTNAME}.lnk" "$INSTDIR\${MAINBINARYNAME}.exe"
    Pop $0
    ${If} $0 = 1
      !insertmacro UnpinShortcut "$SMPROGRAMS\$AppStartMenuFolder\${PRODUCTNAME}.lnk"
      Delete "$SMPROGRAMS\$AppStartMenuFolder\${PRODUCTNAME}.lnk"
      RMDir "$SMPROGRAMS\$AppStartMenuFolder"
    ${EndIf}
    !insertmacro IsShortcutTarget "$SMPROGRAMS\${PRODUCTNAME}.lnk" "$INSTDIR\${MAINBINARYNAME}.exe"
    Pop $0
    ${If} $0 = 1
      !insertmacro UnpinShortcut "$SMPROGRAMS\${PRODUCTNAME}.lnk"
      Delete "$SMPROGRAMS\${PRODUCTNAME}.lnk"
    ${EndIf}

    ; Remove desktop shortcuts
    !insertmacro IsShortcutTarget "$DESKTOP\${PRODUCTNAME}.lnk" "$INSTDIR\${MAINBINARYNAME}.exe"
    Pop $0
    ${If} $0 = 1
      !insertmacro UnpinShortcut "$DESKTOP\${PRODUCTNAME}.lnk"
      Delete "$DESKTOP\${PRODUCTNAME}.lnk"
    ${EndIf}
  ${EndIf}

  ; Remove registry information for add/remove programs
  !if "${INSTALLMODE}" == "both"
    DeleteRegKey SHCTX "${UNINSTKEY}"
  !else if "${INSTALLMODE}" == "perMachine"
    DeleteRegKey HKLM "${UNINSTKEY}"
  !else
    DeleteRegKey HKCU "${UNINSTKEY}"
  !endif

  ; Removes the Autostart entry for ${PRODUCTNAME} from the HKCU Run key if it exists.
  ; This ensures the program does not launch automatically after uninstallation if it exists.
  ; If it doesn't exist, it does nothing.
  ; We do this when not updating (to preserve the registry value on updates)
  ${If} $UpdateMode <> 1
    DeleteRegValue HKCU "Software\Microsoft\Windows\CurrentVersion\Run" "${PRODUCTNAME}"
  ${EndIf}

  ; Delete app data if the checkbox is selected
  ; and if not updating
  ${If} $DeleteAppDataCheckboxState = 1
  ${AndIf} $UpdateMode <> 1
    ; Clear the install location $INSTDIR from registry
    DeleteRegKey SHCTX "${MANUPRODUCTKEY}"
    DeleteRegKey /ifempty SHCTX "${MANUKEY}"

    ; Clear the install language from registry
    DeleteRegValue HKCU "${MANUPRODUCTKEY}" "Installer Language"
    DeleteRegKey /ifempty HKCU "${MANUPRODUCTKEY}"
    DeleteRegKey /ifempty HKCU "${MANUKEY}"

    SetShellVarContext current
    RmDir /r "$APPDATA\${BUNDLEID}"
    RmDir /r "$LOCALAPPDATA\${BUNDLEID}"
  ${EndIf}

  !ifmacrodef NSIS_HOOK_POSTUNINSTALL
    !insertmacro NSIS_HOOK_POSTUNINSTALL
  !endif

  ; Auto close if passive mode or updating
  ${If} $PassiveMode = 1
  ${OrIf} $UpdateMode = 1
    SetAutoClose true
  ${EndIf}
SectionEnd

Function RestorePreviousInstallLocation
  ReadRegStr $4 SHCTX "${MANUPRODUCTKEY}" ""
  ; Reever: до 0.5.6 издатель назывался иначе — папка записана под старым ключом.
  ${IfThen} $4 == "" ${|} ReadRegStr $4 SHCTX "${REEVER_LEGACY_PRODUCTKEY}" "" ${|}
  StrCmp $4 "" +2 0
    StrCpy $INSTDIR $4
FunctionEnd

Function Skip
  Abort
FunctionEnd

Function SkipIfPassive
  ${IfThen} $PassiveMode = 1  ${|} Abort ${|}
FunctionEnd
Function ReeverSkipIfUpgrade
  ${If} $PassiveMode = 1
  ${OrIf} $ReeverUpgrade = 1
    Abort
  ${EndIf}
FunctionEnd

; Reever: установлен Reever другой версии (или версия неизвестна) — это обновление или откат.
; Та же версия — прежняя страница «добавить / переустановить или удалить».
Function ReeverDetectUpgrade
  StrCpy $ReeverUpgrade 0
  StrCpy $ReeverKeepPacks 0
  ${If} $UpdateMode = 1
    Return
  ${EndIf}
  ReadRegStr $0 SHCTX "${UNINSTKEY}" "UninstallString"
  ${If} $0 == ""
    Return
  ${EndIf}
  ReadRegStr $ReeverOldVersion SHCTX "${UNINSTKEY}" "DisplayVersion"
  ${If} $ReeverOldVersion != ""
    ${VersionCompare} "${VERSION}" "$ReeverOldVersion" $0
    ${If} $0 = 0
      Return
    ${EndIf}
  ${EndIf}
  StrCpy $ReeverUpgrade 1
  StrCpy $ReeverKeepPacks 1
FunctionEnd

; Reever: страница обновления — версии в шапке, что сохранится, и галочка, открывающая
; страницы языков интерфейса и моделей. Без галочки кнопка сразу «Установить».
Function ReeverUpdatePage
  ${If} $ReeverOldVersion == ""
    StrCpy $0 "${VERSION}"
  ${Else}
    StrCpy $0 "$ReeverOldVersion → ${VERSION}"
  ${EndIf}
  !insertmacro MUI_HEADER_TEXT "$(reeverUpdateTitle)" "$0"
  nsDialogs::Create 1018
  Pop $1
  ${If} $1 == error
    Abort
  ${EndIf}
  ${IfThen} $(^RTL) = 1 ${|} nsDialogs::SetRTL $(^RTL) ${|}
  ${NSD_CreateLabel} 0 0 100% 30u "$(reeverUpdateText)"
  Pop $0
  ${NSD_CreateCheckbox} 0 34u 100% 10u "$(reeverUpdateChange)"
  Pop $ReeverChangeBox
  ${If} $ReeverKeepPacks <> 1
    ${NSD_Check} $ReeverChangeBox
  ${EndIf}
  ${NSD_OnClick} $ReeverChangeBox ReeverChangeToggled
  Push $1
  Call ReeverDarkDialog
  ; Страница первая: возвращаться некуда.
  GetDlgItem $0 $HWNDPARENT 3
  EnableWindow $0 0
  Call ReeverUpdateButton
  nsDialogs::Show
FunctionEnd

Function ReeverChangeToggled
  Pop $0
  Call ReeverUpdateButton
FunctionEnd

; «Установить», если дальше сразу установка, и «Далее», если ещё страницы языков и моделей.
Function ReeverUpdateButton
  Push $0
  Push $1
  GetDlgItem $0 $HWNDPARENT 1
  ${NSD_GetState} $ReeverChangeBox $1
  ${If} $1 = ${BST_CHECKED}
    SendMessage $0 ${WM_SETTEXT} 0 "STR:$(^NextBtn)"
  ${Else}
    SendMessage $0 ${WM_SETTEXT} 0 "STR:$(^InstallBtn)"
  ${EndIf}
  Pop $1
  Pop $0
FunctionEnd

; Reever: старая версия удаляет свои файлы сама — её деинсталлятор знает свой список, —
; тихо и как при обновлении (/UPDATE): ярлыки, закрепление на панели задач, автозапуск,
; настройки и модели остаются. Не вышло — новые файлы просто лягут поверх.
Function ReeverRemoveOld
  Push $0
  Push $1
  Push $4
  ReadRegStr $4 SHCTX "${MANUPRODUCTKEY}" ""
  ${IfThen} $4 == "" ${|} ReadRegStr $4 SHCTX "${REEVER_LEGACY_PRODUCTKEY}" "" ${|}
  ReadRegStr $1 SHCTX "${UNINSTKEY}" "UninstallString"
  ${If} $4 != ""
  ${AndIf} $1 != ""
    ClearErrors
    ExecWait '$1 /UPDATE /S _?=$4' $0
  ${EndIf}
  Pop $4
  Pop $1
  Pop $0
FunctionEnd

; Reever: при обновлении ярлык на рабочем столе не создаётся заново: какой был, такой и
; остаётся, а удалённый пользователем не возвращается.
Function ReeverFinishShow
  ${If} $ReeverUpgrade = 1
    SendMessage $mui.FinishPage.ShowReadme ${BM_SETCHECK} ${BST_UNCHECKED} 0
    ShowWindow $mui.FinishPage.ShowReadme ${SW_HIDE}
  ${EndIf}
  Call ReeverDarkPage
FunctionEnd

Function un.SkipIfPassive
  ${IfThen} $PassiveMode = 1  ${|} Abort ${|}
FunctionEnd

Function CreateOrUpdateStartMenuShortcut
  ; We used to use product name as MAINBINARYNAME
  ; migrate old shortcuts to target the new MAINBINARYNAME
  StrCpy $R0 0

  !insertmacro IsShortcutTarget "$SMPROGRAMS\$AppStartMenuFolder\${PRODUCTNAME}.lnk" "$INSTDIR\$OldMainBinaryName"
  Pop $0
  ${If} $0 = 1
    !insertmacro SetShortcutTarget "$SMPROGRAMS\$AppStartMenuFolder\${PRODUCTNAME}.lnk" "$INSTDIR\${MAINBINARYNAME}.exe"
    StrCpy $R0 1
  ${EndIf}

  !insertmacro IsShortcutTarget "$SMPROGRAMS\${PRODUCTNAME}.lnk" "$INSTDIR\$OldMainBinaryName"
  Pop $0
  ${If} $0 = 1
    !insertmacro SetShortcutTarget "$SMPROGRAMS\${PRODUCTNAME}.lnk" "$INSTDIR\${MAINBINARYNAME}.exe"
    StrCpy $R0 1
  ${EndIf}

  ${If} $R0 = 1
    Return
  ${EndIf}

  ; Skip creating shortcut if in update mode or no shortcut mode
  ; but always create if migrating from wix
  ${If} $WixMode = 0
    ${If} $UpdateMode = 1
    ${OrIf} $NoShortcutMode = 1
      Return
    ${EndIf}
  ${EndIf}

  !if "${STARTMENUFOLDER}" != ""
    CreateDirectory "$SMPROGRAMS\$AppStartMenuFolder"
    CreateShortcut "$SMPROGRAMS\$AppStartMenuFolder\${PRODUCTNAME}.lnk" "$INSTDIR\${MAINBINARYNAME}.exe"
    !insertmacro SetLnkAppUserModelId "$SMPROGRAMS\$AppStartMenuFolder\${PRODUCTNAME}.lnk"
  !else
    CreateShortcut "$SMPROGRAMS\${PRODUCTNAME}.lnk" "$INSTDIR\${MAINBINARYNAME}.exe"
    !insertmacro SetLnkAppUserModelId "$SMPROGRAMS\${PRODUCTNAME}.lnk"
  !endif
FunctionEnd

Function CreateOrUpdateDesktopShortcut
  ; We used to use product name as MAINBINARYNAME
  ; migrate old shortcuts to target the new MAINBINARYNAME
  !insertmacro IsShortcutTarget "$DESKTOP\${PRODUCTNAME}.lnk" "$INSTDIR\$OldMainBinaryName"
  Pop $0
  ${If} $0 = 1
    !insertmacro SetShortcutTarget "$DESKTOP\${PRODUCTNAME}.lnk" "$INSTDIR\${MAINBINARYNAME}.exe"
    Return
  ${EndIf}

  ; Skip creating shortcut if in update mode or no shortcut mode
  ; but always create if migrating from wix
  ${If} $WixMode = 0
    ${If} $UpdateMode = 1
    ${OrIf} $NoShortcutMode = 1
      Return
    ${EndIf}
  ${EndIf}

  CreateShortcut "$DESKTOP\${PRODUCTNAME}.lnk" "$INSTDIR\${MAINBINARYNAME}.exe"
  !insertmacro SetLnkAppUserModelId "$DESKTOP\${PRODUCTNAME}.lnk"
FunctionEnd
