; Current-user installer, adapted from Tauri CLI 2.12.3 installer.nsi.
; License for the Tauri portions follows.
;
; MIT License
;
; Copyright (c) 2017 - Present Tauri Apps Contributors
;
; Permission is hereby granted, free of charge, to any person obtaining a copy
; of this software and associated documentation files (the "Software"), to deal
; in the Software without restriction, including without limitation the rights
; to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
; copies of the Software, and to permit persons to whom the Software is
; furnished to do so, subject to the following conditions:
;
; The above copyright notice and this permission notice shall be included in all
; copies or substantial portions of the Software.
;
; THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
; IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
; FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
; AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
; LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
; OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
; SOFTWARE.

Unicode true
ManifestDPIAware true
ManifestDPIAwareness PerMonitorV2
!if "{{compression}}" == "none"
  SetCompress off
!else
  SetCompressor /SOLID "{{compression}}"
!endif
{{#if signed_plugins_path}}
!addplugindir "{{signed_plugins_path}}"
{{/if}}

!include MUI2.nsh
!include FileFunc.nsh
!include x64.nsh
!include WordFunc.nsh
!include "utils.nsh"
!include "FileAssociation.nsh"
!include "Win\COM.nsh"
!include "Win\Propkey.nsh"
!include "Win\RestartManager.nsh"
!include "{{installer_hooks}}"

!define WEBVIEW2APPGUID "{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}"

!define MANUFACTURER "{{manufacturer}}"
!define PRODUCTNAME "{{product_name}}"
!define VERSION "{{version}}"
!define VERSIONWITHBUILD "{{version_with_build}}"
!define HOMEPAGE "{{homepage}}"
!define INSTALLMODE "{{install_mode}}"
!define LICENSE "{{license}}"
!define INSTALLERICON "{{installer_icon}}"
!define SIDEBARIMAGE "{{sidebar_image}}"
!define HEADERIMAGE "{{header_image}}"
!define UNINSTALLERICON "{{uninstaller_icon}}"
!define UNINSTALLERHEADERIMAGE "{{uninstaller_header_image}}"
!define MAINBINARYNAME "{{main_binary_name}}"
!define MAINBINARYSRCPATH "{{main_binary_path}}"
!define BUNDLEID "{{bundle_id}}"
!define COPYRIGHT "{{copyright}}"
!define OUTFILE "{{out_file}}"
!define ARCH "{{arch}}"
!define ADDITIONALPLUGINSPATH "{{additional_plugins_path}}"
!define ALLOWDOWNGRADES "{{allow_downgrades}}"
!define DISPLAYLANGUAGESELECTOR "{{display_language_selector}}"
!define INSTALLWEBVIEW2MODE "{{install_webview2_mode}}"
!define WEBVIEW2INSTALLERARGS "{{webview2_installer_args}}"
!define WEBVIEW2BOOTSTRAPPERPATH "{{webview2_bootstrapper_path}}"
!define WEBVIEW2INSTALLERPATH "{{webview2_installer_path}}"
!define MINIMUMWEBVIEW2VERSION "{{minimum_webview2_version}}"
!define UNINSTKEY "Software\Microsoft\Windows\CurrentVersion\Uninstall\${PRODUCTNAME}"
!define MANUKEY "Software\${MANUFACTURER}"
!define MANUPRODUCTKEY "${MANUKEY}\${PRODUCTNAME}"
!define UNINSTALLERSIGNCOMMAND "{{uninstaller_sign_cmd}}"
!define ESTIMATEDSIZE "{{estimated_size}}"
!define STARTMENUFOLDER "{{start_menu_folder}}"

; Only the reviewed current-user x64 deployment is supported.
!if "${INSTALLMODE}" != "currentUser"
  !error "Review the installation scope before changing INSTALLMODE"
!endif
!if "${ARCH}" != "x64"
  !error "Review registry views before changing ARCH"
!endif
RequestExecutionLevel user
Var PassiveMode
Var UpdateMode
Var NoShortcutMode

Name "${PRODUCTNAME}"
BrandingText "${COPYRIGHT}"
OutFile "${OUTFILE}"
!define PLACEHOLDER_INSTALL_DIR "placeholder\${PRODUCTNAME}"
InstallDir "${PLACEHOLDER_INSTALL_DIR}"

VIProductVersion "${VERSIONWITHBUILD}"
VIAddVersionKey "ProductName" "${PRODUCTNAME}"
VIAddVersionKey "FileDescription" "${PRODUCTNAME}"
VIAddVersionKey "LegalCopyright" "${COPYRIGHT}"
VIAddVersionKey "FileVersion" "${VERSION}"
VIAddVersionKey "ProductVersion" "${VERSION}"

# additional plugins
!addplugindir "${ADDITIONALPLUGINSPATH}"
!if "${UNINSTALLERSIGNCOMMAND}" != ""
  !uninstfinalize '${UNINSTALLERSIGNCOMMAND}'
!endif
!if "${INSTALLERICON}" != ""
  !define MUI_ICON "${INSTALLERICON}"
!endif
!if "${UNINSTALLERICON}" != ""
  !define MUI_UNICON "${UNINSTALLERICON}"
!endif

; Never launch a prior installation's UninstallString or remove an old binary
; by name. Maintenance goes through the same ownership checks as /UPDATE.
!define MUI_PAGE_CUSTOMFUNCTION_PRE SkipIfPassive
!insertmacro MUI_PAGE_WELCOME
!if "${LICENSE}" != ""
  !define MUI_PAGE_CUSTOMFUNCTION_PRE SkipIfPassive
  !insertmacro MUI_PAGE_LICENSE "${LICENSE}"
!endif
!define MUI_PAGE_CUSTOMFUNCTION_PRE SkipIfPassive
!insertmacro MUI_PAGE_DIRECTORY
!insertmacro MUI_PAGE_INSTFILES
!define MUI_FINISHPAGE_NOAUTOCLOSE
!define MUI_FINISHPAGE_SHOWREADME
!define MUI_FINISHPAGE_SHOWREADME_TEXT "$(createDesktop)"
!define MUI_FINISHPAGE_SHOWREADME_FUNCTION CreateDesktopShortcut
!define MUI_FINISHPAGE_RUN
!define MUI_FINISHPAGE_RUN_FUNCTION RunMainBinary
!define MUI_PAGE_CUSTOMFUNCTION_PRE SkipIfPassive
!insertmacro MUI_PAGE_FINISH

; User data and shared caches are outside the installer payload.
!define MUI_PAGE_CUSTOMFUNCTION_PRE un.SkipIfPassive
!insertmacro MUI_UNPAGE_CONFIRM
!insertmacro MUI_UNPAGE_INSTFILES

{{#each languages}}
!insertmacro MUI_LANGUAGE "{{this}}"
{{/each}}
!insertmacro MUI_RESERVEFILE_LANGDLL
{{#each language_files}}
  !include "{{this}}"
{{/each}}

Function SkipIfPassive
  ${IfThen} $PassiveMode = 1 ${|} Abort ${|}
FunctionEnd

Function un.SkipIfPassive
  ${IfThen} $PassiveMode = 1 ${|} Abort ${|}
FunctionEnd

Function .onInit
  !insertmacro SetContext
  Call MokuAcquire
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
  ${If} $INSTDIR == "${PLACEHOLDER_INSTALL_DIR}"
    StrCpy $INSTDIR "$LOCALAPPDATA\${PRODUCTNAME}"
    ReadRegStr $4 SHCTX "${MANUPRODUCTKEY}" ""
    ${IfThen} $4 != "" ${|} StrCpy $INSTDIR $4 ${|}
  ${EndIf}
FunctionEnd

Function un.onInit
  !insertmacro SetContext
  Call un.MokuAcquire
  ${GetOptions} $CMDLINE "/P" $PassiveMode
  ${IfNot} ${Errors}
    StrCpy $PassiveMode 1
  ${EndIf}

  ${GetOptions} $CMDLINE "/UPDATE" $UpdateMode
  ${IfNot} ${Errors}
    StrCpy $UpdateMode 1
  ${EndIf}
FunctionEnd

Section WebView2
  !if "${INSTALLWEBVIEW2MODE}" == "downloadBootstrapper"
    ${If} ${RunningX64}
      ReadRegStr $4 HKLM "SOFTWARE\WOW6432Node\Microsoft\EdgeUpdate\Clients\${WEBVIEW2APPGUID}" "pv"
    ${Else}
      ReadRegStr $4 HKLM "SOFTWARE\Microsoft\EdgeUpdate\Clients\${WEBVIEW2APPGUID}" "pv"
    ${EndIf}
    ${If} $4 == ""
      ReadRegStr $4 HKCU "SOFTWARE\Microsoft\EdgeUpdate\Clients\${WEBVIEW2APPGUID}" "pv"
    ${EndIf}
    ${If} $4 == ""
    ${AndIf} $UpdateMode <> 1
      InitPluginsDir
      System::Call 'ole32::CoCreateGuid(g .r0) i.r1'
      StrCmp $1 0 0 webview_failed
      StrCmp $0 "" webview_failed
      StrCpy $6 "$PLUGINSDIR\WebView2-$0.exe"
      IfFileExists "$6" webview_failed
      DetailPrint "$(webview2Downloading)"
      NSISdl::download "https://go.microsoft.com/fwlink/p/?LinkId=2124703" "$6"
      Pop $0
      StrCmp $0 "success" 0 webview_failed
      ClearErrors
      ExecWait '"$6" ${WEBVIEW2INSTALLERARGS} /install' $1
      IfErrors webview_failed
      StrCmp $1 0 webview_ready
      webview_failed:
        SetErrorLevel 1
        Abort "$(webview2AbortError)"
      webview_ready:
    ${EndIf}
  !else if "${INSTALLWEBVIEW2MODE}" != "skip"
    !error "Review the WebView2 installer source before changing modes"
  !endif
SectionEnd

Section Install
  !insertmacro NSIS_HOOK_PREINSTALL
  !insertmacro CheckIfAppIsRunning "$INSTDIR\${MAINBINARYNAME}.exe" "${PRODUCTNAME}"
  InitPluginsDir
  SetOutPath "$PLUGINSDIR\payload"
  File "${MAINBINARYSRCPATH}"
  {{#each resources_dirs}}
    CreateDirectory "$PLUGINSDIR\payload\\{{this}}"
  {{/each}}
  {{#each resources}}
    File /a "/oname={{this.[1]}}" "{{no-escape @key}}"
  {{/each}}
  {{#each binaries}}
    File /a "/oname={{this}}" "{{no-escape @key}}"
  {{/each}}
  ; Create file associations
  {{#each file_associations}}
    !error "File associations need an ownership contract"
  {{/each}}
  {{#each deep_link_protocols}}
    !error "Deep links need an ownership contract"
  {{/each}}
  WriteUninstaller "$PLUGINSDIR\payload\uninstall.exe"
  !insertmacro MokuPublish

  !insertmacro MokuExpect "" "$INSTDIR"
  WriteRegStr SHCTX "${MANUPRODUCTKEY}" "" $INSTDIR
  !insertmacro MokuExpect "MainBinaryName" "${MAINBINARYNAME}.exe"
  WriteRegStr SHCTX "${UNINSTKEY}" "MainBinaryName" "${MAINBINARYNAME}.exe"

  ; Registry information for add/remove programs
  !insertmacro MokuExpect "DisplayName" "${PRODUCTNAME}"
  WriteRegStr SHCTX "${UNINSTKEY}" "DisplayName" "${PRODUCTNAME}"
  !insertmacro MokuExpect "DisplayIcon" "$\"$INSTDIR\${MAINBINARYNAME}.exe$\""
  WriteRegStr SHCTX "${UNINSTKEY}" "DisplayIcon" "$\"$INSTDIR\${MAINBINARYNAME}.exe$\""
  !insertmacro MokuExpect "DisplayVersion" "${VERSION}"
  WriteRegStr SHCTX "${UNINSTKEY}" "DisplayVersion" "${VERSION}"
  !insertmacro MokuExpect "Publisher" "${MANUFACTURER}"
  WriteRegStr SHCTX "${UNINSTKEY}" "Publisher" "${MANUFACTURER}"
  !insertmacro MokuExpect "InstallLocation" "$\"$INSTDIR$\""
  WriteRegStr SHCTX "${UNINSTKEY}" "InstallLocation" "$\"$INSTDIR$\""
  !insertmacro MokuExpect "UninstallString" "$\"$INSTDIR\uninstall.exe$\""
  WriteRegStr SHCTX "${UNINSTKEY}" "UninstallString" "$\"$INSTDIR\uninstall.exe$\""
  !insertmacro MokuExpect "NoModify" "1"
  WriteRegDWORD SHCTX "${UNINSTKEY}" "NoModify" "1"
  !insertmacro MokuExpect "NoRepair" "1"
  WriteRegDWORD SHCTX "${UNINSTKEY}" "NoRepair" "1"
  !insertmacro MokuExpect "EstimatedSize" "${ESTIMATEDSIZE}"
  WriteRegDWORD SHCTX "${UNINSTKEY}" "EstimatedSize" "${ESTIMATEDSIZE}"
  !if "${HOMEPAGE}" != ""
    !insertmacro MokuExpect "URLInfoAbout" "${HOMEPAGE}"
    WriteRegStr SHCTX "${UNINSTKEY}" "URLInfoAbout" "${HOMEPAGE}"
    !insertmacro MokuExpect "URLUpdateInfo" "${HOMEPAGE}"
    WriteRegStr SHCTX "${UNINSTKEY}" "URLUpdateInfo" "${HOMEPAGE}"
    !insertmacro MokuExpect "HelpLink" "${HOMEPAGE}"
    WriteRegStr SHCTX "${UNINSTKEY}" "HelpLink" "${HOMEPAGE}"
  !endif
  !insertmacro NSIS_HOOK_POSTINSTALL

  ; Shortcut working directory only. Do not use SetOutPath to create paths here.
  StrCpy $OUTDIR "$INSTDIR"

  Call CreateStartShortcut
  ${If} $PassiveMode = 1
  ${OrIf} ${Silent}
    Call CreateDesktopShortcut
  ${EndIf}
  !insertmacro MokuCommit
  ${IfThen} $PassiveMode = 1 ${|} SetAutoClose true ${|}
SectionEnd

Function CreateStartShortcut
  ${If} $NoShortcutMode <> 1
  ${AndIf} $UpdateMode <> 1
    InitPluginsDir
    ClearErrors
    CreateShortcut "$PLUGINSDIR\start.lnk" "$INSTDIR\${MAINBINARYNAME}.exe"
    IfErrors start_failed
    !insertmacro SetLnkAppUserModelId "$PLUGINSDIR\start.lnk"
    !insertmacro MokuShortcut start "$SMPROGRAMS"
    Return
    start_failed:
      !insertmacro MokuShortcutFailed "Start menu"
  ${EndIf}
FunctionEnd

Function CreateDesktopShortcut
  ${If} $NoShortcutMode <> 1
  ${AndIf} $UpdateMode <> 1
    InitPluginsDir
    ClearErrors
    CreateShortcut "$PLUGINSDIR\desktop.lnk" "$INSTDIR\${MAINBINARYNAME}.exe"
    IfErrors desktop_failed
    !insertmacro SetLnkAppUserModelId "$PLUGINSDIR\desktop.lnk"
    !insertmacro MokuShortcut desktop "$DESKTOP"
    Return
    desktop_failed:
      !insertmacro MokuShortcutFailed "desktop"
  ${EndIf}
FunctionEnd

; Both entry points run after SetContext and before reading remembered paths.
; Define them here so that makensis has loaded the package-specific plug-in.
!macro MokuEntry prefix
Function ${prefix}MokuAcquire
  ; Keep System.dll mapped until the guard has checked both loaded images.
  System::Call /NOUNLOAD 'kernel32::GetCurrentProcessId() i.r0'
  MokuGuard::Acquire /NOUNLOAD "$LOCALAPPDATA" "${MANUFACTURER}" "${MOKU_INI_FILE}" "$DESKTOP\" "$SMPROGRAMS\"
  System::Call 'kernel32::GetCurrentProcessId() i.r0'
  Pop $0
  ${If} $0 != 0
    Pop $1
    MessageBox MB_OK|MB_ICONSTOP "$1 (error $0). Close the app and retry with the original setup /RECOVER." /SD IDOK
    SetErrorLevel $0
    MokuGuard::Release
    Quit
  ${EndIf}
  ClearErrors
  ${GetOptions} $CMDLINE "/RECOVER" $0
  ${IfNot} ${Errors}
    SetErrorLevel 0
    MokuGuard::Release
    Quit
  ${EndIf}
FunctionEnd
!macroend
!insertmacro MokuEntry ""
!insertmacro MokuEntry "un."

Function RunMainBinary
  MokuGuard::Release /NOUNLOAD
  nsis_tauri_utils::RunAsUser "$INSTDIR\${MAINBINARYNAME}.exe" ""
FunctionEnd

Function .onInstSuccess
  ; Last call drops the loaded DLL before NSIS cleans its private directory.
  MokuGuard::Release
  ; Check for `/R` flag only in silent and passive installers because
  ; GUI installer has a toggle for the user to (re)start the app
  ${If} $PassiveMode = 1
  ${OrIf} ${Silent}
    ${GetOptions} $CMDLINE "/R" $R0
    ${IfNot} ${Errors}
      ${GetOptions} $CMDLINE "/ARGS" $R0
      nsis_tauri_utils::RunAsUser "$INSTDIR\${MAINBINARYNAME}.exe" "$R0"
    ${EndIf}
  ${EndIf}
FunctionEnd

Section Uninstall
  !insertmacro NSIS_HOOK_PREUNINSTALL
  !insertmacro CheckIfAppIsRunning "$INSTDIR\${MAINBINARYNAME}.exe" "${PRODUCTNAME}"
  ; Compile-time guard requires this exact successor. The hook skips it.
  Delete "$INSTDIR\${MAINBINARYNAME}.exe"
  ; Delete resources
  {{#each resources}}
    ; MokuRemove "{{this.[1]}}"
  {{/each}}
  {{#each binaries}}
    ; MokuRemove "{{this}}"
  {{/each}}
  ; Delete app associations
  !insertmacro MokuRemoveOwned
  !insertmacro MokuBeforeUnregister
  DeleteRegKey HKCU "${UNINSTKEY}"
  !insertmacro NSIS_HOOK_POSTUNINSTALL
  !insertmacro MokuCommit
  MokuGuard::Release
  ${If} $PassiveMode = 1
  ${OrIf} $UpdateMode = 1
    SetAutoClose true
  ${EndIf}
SectionEnd
