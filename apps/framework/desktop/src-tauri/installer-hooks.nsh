; Tauri calls this macro before replacing or removing the host. Its default
; silent path requests forced shutdown of every process using the file.
; Wait for transient readers and never stop a process we do not own.
!ifmacrodef CheckIfAppIsRunning
  !macroundef CheckIfAppIsRunning
!else
  !error "Expected Tauri utils.nsh before installer-hooks.nsh"
!endif
!define MOKU_UNINSTALL_GUARD "${__FILEDIR__}\check-uninstall.mjs"
!define MOKU_MANIFEST "${__FILEDIR__}\installer-manifest.mjs"

; Read the identity of the open file ($2) into $3. Empty means unverifiable.
; FileBasicInfo has the creation time at offset 0 and attributes at offset 32.
; FileIdInfo contains the volume serial and the complete 128-bit identifier.
!macro MokuReadHostIdentity
  Push $4
  Push $5
  Push $6
  Push $7
  StrCpy $3 ""
  System::Alloc 40
  Pop $4
  ${If} $4 P<> 0
    System::Call 'kernel32::GetFileInformationByHandleEx(p r2, i 0, p r4, i 40) i.r5'
    ${If} $5 != 0
      System::Call '*$4(l .r5, l, l, l, i .r6)'
      IntOp $6 $6 & 0x410 ; directory or reparse point
      !ifdef MOKU_RECORD_DIRECTORY
      ${If} $6 = 0x10
      !else
      ${If} $6 == 0
      !endif
        System::Call 'kernel32::GetFileInformationByHandleEx(p r2, i 18, p r4, i 24) i.r6'
        ${If} $6 != 0
          System::Call '*$4(l .r6, l .r7, l .r3)'
          StrCpy $3 "v1:$6:$7:$3:$5"
        ${EndIf}
      ${EndIf}
    ${EndIf}
    System::Free $4
  ${EndIf}
  Pop $7
  Pop $6
  Pop $5
  Pop $4
!macroend

; Hash the already verified, exclusively open file ($2) from its initial
; position. Return hex in $3, or an empty string on any read or hash error.
!macro MokuHashHost
  Push $4
  Push $5
  Push $6
  Push $7
  Push $8
  StrCpy $3 ""
  System::Call 'bcrypt::BCryptOpenAlgorithmProvider(*p .r4, w "SHA256", p 0, i 0) i.r7'
  StrCmp $7 0 0 moku_hash_done
  System::Call 'bcrypt::BCryptCreateHash(p r4, *p .r5, p 0, i 0, p 0, i 0, i 0) i.r7'
  StrCmp $7 0 0 moku_hash_close
  System::Alloc 65536
  Pop $6
  StrCmp $6 0 moku_hash_destroy
  moku_hash_read:
    System::Call 'kernel32::ReadFile(p r2, p r6, i 65536, *i .r8, p 0) i.r7'
    StrCmp $7 0 moku_hash_free
    StrCmp $8 0 moku_hash_finish
    System::Call 'bcrypt::BCryptHashData(p r5, p r6, i r8, i 0) i.r7'
    StrCmp $7 0 moku_hash_read moku_hash_free
  moku_hash_finish:
    System::Call 'bcrypt::BCryptFinishHash(p r5, p r6, i 32, i 0) i.r7'
    StrCmp $7 0 0 moku_hash_free
    ; CRYPT_STRING_HEXRAW | CRYPT_STRING_NOCRLF
    System::Call 'crypt32::CryptBinaryToStringW(p r6, i 32, i 0x4000000c, w .r3, *i 65) i.r7'
    StrCmp $7 0 0 moku_hash_free
    StrCpy $3 ""
  moku_hash_free:
    System::Free $6
  moku_hash_destroy:
    System::Call 'bcrypt::BCryptDestroyHash(p r5)'
  moku_hash_close:
    System::Call 'bcrypt::BCryptCloseAlgorithmProvider(p r4, i 0)'
  moku_hash_done:
  Pop $8
  Pop $7
  Pop $6
  Pop $5
  Pop $4
!macroend

; The NSIS plug-in is compiled from the manifest for this package. It never
; accepts arbitrary resource names from the registry or the command line.
Var MokuCommitted
!macro MokuUndo
  MokuGuard::Rollback
  Pop $R8
  ${If} $R8 != 0
    Pop $R9
    !ifdef MOKU_PRIVATE_GUARD_REPORT
      FileOpen $R7 "${MOKU_PRIVATE_GUARD_REPORT}" a
      FileSeek $R7 0 END
      FileWrite $R7 "88 $R9$\r$\n"
      FileClose $R7
    !endif
    SetErrorLevel 88
    Abort "Rollback incomplete. Preserve both copies. $R9"
  ${EndIf}
!macroend

!macro MokuGuardResult
  Pop $0
  ${If} $0 != 0
    Pop $1
    !ifdef MOKU_PRIVATE_GUARD_REPORT
      FileOpen $2 "${MOKU_PRIVATE_GUARD_REPORT}" a
      FileSeek $2 0 END
      FileWrite $2 "$0 $1$\r$\n"
      FileClose $2
    !endif
    SetErrorLevel $0
    !insertmacro MokuUndo
    Abort "Maintenance stopped at $1 (error $0). Check free space, access and the original installation before retrying."
  ${EndIf}
  Pop $0
!macroend

!macro MokuPreflight mode
  !ifndef MOKU_INI_FILE
    !define MOKU_INI_FILE ""
  !endif
  Push $0
  MokuGuard::Begin /NOUNLOAD "${mode}" "$INSTDIR" "${MOKU_INI_FILE}" "$EXEPATH" "$DESKTOP" "$SMPROGRAMS" "${MANUFACTURER}"
  !insertmacro MokuGuardResult
!macroend

!macro MokuExpect name value
  Push $0
  MokuGuard::Expect /NOUNLOAD "${name}" "${value}"
  !insertmacro MokuGuardResult
!macroend

!macro MokuBeforeUnregister
  Push $0
  MokuGuard::BeforeUnregister /NOUNLOAD
  !insertmacro MokuGuardResult
!macroend

!macro MokuCommit
  Push $0
  MokuGuard::Commit /NOUNLOAD
  !insertmacro MokuGuardResult
  StrCpy $MokuCommitted 1
!macroend

!macro MokuPublish
  Push $0
  MokuGuard::Stage /NOUNLOAD "$PLUGINSDIR\payload"
  !insertmacro MokuGuardResult
  Push $0
  Push $1
    ReadRegStr $0 SHCTX "${UNINSTKEY}" "MokuReceipt"
    StrCpy $1 $0 3
    ${If} $1 == "v1|"
      ClearErrors
      !insertmacro MokuExpect "MokuReceipt" "pending"
      WriteRegStr SHCTX "${UNINSTKEY}" "MokuReceipt" "pending"
      IfErrors moku_receipt_denied
      ReadRegStr $0 SHCTX "${UNINSTKEY}" "MokuReceipt"
      StrCmpS $0 "pending" moku_receipt_ready
      moku_receipt_denied:
        SetErrorLevel 73
        !insertmacro MokuUndo
        Abort "Cannot update the existing installation receipt. Check account access and retry."
    ${EndIf}
    moku_receipt_ready:
  Pop $1
  Pop $0
  Push $0
  MokuGuard::Publish /NOUNLOAD
  !insertmacro MokuGuardResult
!macroend

!macro MokuRemoveOwned
  Push $0
  MokuGuard::RemoveOwned /NOUNLOAD
  !insertmacro MokuGuardResult
!macroend

!macro MokuShortcutFailed name
  ${If} $MokuCommitted == 1
    DetailPrint "Optional ${name} shortcut failed after installation."
  ${Else}
    SetErrorLevel 86
    !insertmacro MokuUndo
    Abort "Failed to create the ${name} shortcut. Check the shortcut directory and retry."
  ${EndIf}
!macroend

!macro MokuShortcut name directory
  Push $0
  MokuGuard::Shortcut /NOUNLOAD "${directory}" "$PLUGINSDIR\${name}.lnk"
  Pop $0
  ${If} $0 == "conflict"
    !insertmacro MokuShortcutFailed "${name}"
  ${ElseIf} $0 != ""
    ClearErrors
    !insertmacro MokuExpect "MokuLink.${name}" "$0"
    WriteRegStr SHCTX "${UNINSTKEY}" "MokuLink.${name}" "$0"
    ${If} ${Errors}
      !insertmacro MokuShortcutFailed "${name}"
    ${EndIf}
  ${EndIf}
  Pop $0
!macroend

!macro CheckIfAppIsRunning executablePath productName
  ${If} ${FileExists} "${executablePath}"
    Push $R0
    Push $0
    Push $1
    Push $2
    Push $3
    Push $4
    System::Call 'kernel32::GetTickCount() i.r4'
    ${Do}
      ; Reusing a session can keep reporting a reader after it releases the file.
      !insertmacro RestartManager_StartSession $R0
      ${If} $R0 != ""
        !insertmacro RestartManager_RegisterFile $R0 "${executablePath}"
        ${If} $0 != 0
          !insertmacro RestartManager_EndSession $R0
          StrCpy $R0 ""
        ${EndIf}
      ${EndIf}
      ${If} $R0 != ""
        System::Call 'RSTRTMGR::RmGetList(i R0, *i .r1, *i 0, p 0, *i .r3) i .r0'
        !insertmacro RestartManager_EndSession $R0
      ${Else}
        ; Some user profiles cannot open a Restart Manager session.
        ; Probe exclusive access to the existing file without writing to it.
        System::Call 'kernel32::CreateFileW(w "${executablePath}", i 0xC0010000, i 0, p 0, i 3, i 128, p 0) p.r2 ?e'
        Pop $0
        ${If} $2 P<> -1
          System::Call 'kernel32::CloseHandle(p r2)'
          StrCpy $0 0
        ${ElseIf} $0 == 32
          StrCpy $0 ${ERROR_MORE_DATA}
        ${EndIf}
      ${EndIf}
      ${If} $0 != ${ERROR_MORE_DATA}
        ${ExitDo}
      ${EndIf}
      System::Call 'kernel32::GetTickCount() i.r1'
      IntOp $1 $1 - $4
      ${If} $1 >= 4000
        ${ExitDo}
      ${EndIf}
      Sleep 100
    ${Loop}
    ${If} $0 == ${ERROR_MORE_DATA}
      MokuGuard::Release
      SetErrorLevel 77
      Abort "The ${productName} executable is still in use. Close the application and retry."
    ${ElseIf} $0 != 0
      MokuGuard::Release
      SetErrorLevel 78
      Abort "Cannot verify access to ${productName} (error $0). Check file access and retry."
    ${EndIf}
    Pop $4
    Pop $3
    Pop $2
    Pop $1
    Pop $0
    Pop $R0
  ${EndIf}

  ; Tauri's next Delete ignores failure. Remove and verify the host here,
  ; before any resources, the uninstaller or the registration can be lost.
  !ifdef MOKU_CHECK_UNINSTALL_DELETE
    !undef MOKU_CHECK_UNINSTALL_DELETE
    !tempfile MOKU_DIGEST_FILE
    !execute 'node "${MOKU_UNINSTALL_GUARD}" "${__FILEDIR__}\${__FILE__}" "${__LINE__}" "${MAINBINARYSRCPATH}" "${MOKU_DIGEST_FILE}"' = 0
    !define /file MOKU_HOST_SHA256 "${MOKU_DIGEST_FILE}"
    !delfile "${MOKU_DIGEST_FILE}"
    !undef MOKU_DIGEST_FILE
    !if "${MOKU_HOST_SHA256}" == ""
      !error "Missing host SHA-256 for uninstall"
    !endif
    !insertmacro MokuPreflight uninstall
    !define MOKU_UNINSTALL_DELETE_CHECKED
    Push $0
    Push $1
    Push $2
    Push $3
    ; DELETE | FILE_READ_ATTRIBUTES | FILE_READ_DATA, no sharing, OPEN_EXISTING, OPEN_REPARSE_POINT.
    ; Transfer the verified handle to reversible storage. Never reopen by name.
    System::Call 'kernel32::CreateFileW(w "${executablePath}", i 0x10081, i 0, p 0, i 3, i 0x200000, p 0) p.r2 ?e'
    Pop $1
    StrCpy $0 0
    ${If} $2 P<> -1
      !insertmacro MokuReadHostIdentity
      StrCpy $0 82
      StrCmp $3 "" moku_close_host
      ReadRegStr $1 SHCTX "${UNINSTKEY}" "MokuHostIdentity"
      StrCmpS $1 $3 0 moku_close_host
      !insertmacro MokuHashHost
      StrCpy $0 83
      StrCmp $3 "${MOKU_HOST_SHA256}" 0 moku_close_host
      MokuGuard::RetireHost /NOUNLOAD "$2"
      Pop $0
      ${If} $0 != 0
        Pop $1
      ${EndIf}
      moku_close_host:
      System::Call 'kernel32::CloseHandle(p r2) i.r1'
      ${If} $1 == 0
        StrCpy $0 79
      ${EndIf}
    ${ElseIf} $1 != 2 ; ERROR_FILE_NOT_FOUND
    ${AndIf} $1 != 3 ; ERROR_PATH_NOT_FOUND
      StrCpy $0 79
    ${EndIf}
    Pop $3
    Pop $2
    ${If} $0 == 82
      SetErrorLevel 82
      !insertmacro MokuUndo
      Abort "Cannot verify that the file at ${executablePath} belongs to this installation. Preserve it and restore the original executable before retrying."
    ${ElseIf} $0 == 83
      SetErrorLevel 83
      !insertmacro MokuUndo
      Abort "Cannot verify the contents of ${executablePath} against the installed package. Preserve the file and check its contents before retrying."
    ${ElseIf} $0 != 0
      SetErrorLevel 79
      !insertmacro MokuUndo
      Abort "Cannot remove the ${productName} executable. Close any readers and check file access before retrying."
    ${EndIf}
    System::Call 'kernel32::GetFileAttributesW(w "${executablePath}") i.r0 ?e'
    Pop $1
    ${If} $0 != -1
      StrCpy $1 0 ; Still visible. GetLastError is undefined on success.
    ${EndIf}
    ${If} $1 != 2
    ${AndIf} $1 != 3
      SetErrorLevel 79
      !insertmacro MokuUndo
      Abort "Cannot confirm removal of the ${productName} executable. Check file access and retry uninstall."
    ${EndIf}
    Pop $1
    Pop $0
    ; The build guard above verifies the next instruction is Tauri's Delete.
    ; A second deletion by path could remove a newly created, unrelated file.
    Goto +2
  !else
    ; Only the installer reaches this branch. Do not invalidate evidence on a
    ; busy or denied preflight, or create an uninstall key before a first install.
    Push $0
    Push $1
    !insertmacro MokuPreflight install
    !insertmacro MokuCapturePrior
    Pop $1
    Pop $0
  !endif
!macroend

; The current-user Tauri installer can finish successfully even when every
; WriteRegStr fails. Test access without creating keys or changing their ACLs.
!macro MokuCheckRegistrationKey KEY
  StrCpy $0 "${KEY}"
  StrCpy $1 0x0002 ; KEY_SET_VALUE for an existing key
  ${Do}
    !if "${ARCH}" == "x64"
      IntOp $1 $1 | 0x0100 ; KEY_WOW64_64KEY, matching Tauri's SetContext
    !endif
    System::Call 'advapi32::RegOpenKeyExW(p 0x80000001, w r0, i 0, i r1, *p .r2) i.r3'
    ${If} $3 == 0
      System::Call 'advapi32::RegCloseKey(p r2)'
      ${ExitDo}
    ${EndIf}
    ; For a fresh installation check the nearest existing parent. A clean
    ; profile need not have the Uninstall or publisher key yet.
    ${If} $3 != 2 ; ERROR_FILE_NOT_FOUND
      Goto moku_access_failed
    ${EndIf}
    ${GetParent} "$0" $0
    StrCmp $0 "" moku_access_failed
    StrCpy $1 0x0004 ; KEY_CREATE_SUB_KEY
  ${Loop}
!macroend

; Snapshot the presence of each declared target before File runs. Existing
; objects remain explicitly distinct from newly observed paths, even if equal.
!macro MokuPrior index path
  Var /GLOBAL MokuPrior${index}
  StrCpy $MokuPrior${index} "unknown"
  System::Call 'kernel32::GetFileAttributesW(w "$INSTDIR\${path}") i.r0 ?e'
  Pop $1
  ${If} $0 != -1
    StrCpy $MokuPrior${index} "existing"
  ${ElseIf} $1 == 2
  ${OrIf} $1 == 3
    StrCpy $MokuPrior${index} "new"
  ${EndIf}
!macroend

Var MokuGeneration
Var MokuRoot
Var MokuIdentity

; Input $0 is an absolute path. Inspect the bytes and identity on the same
; read handle. The current step only records evidence, never authorizes deletion.
Function MokuObserveFile
  StrCpy $MokuIdentity ""
  System::Call 'kernel32::CreateFileW(w r0, i 0x81, i 1, p 0, i 3, i 0x200000, p 0) p.r2'
  StrCpy $3 ""
  StrCmp $2 -1 moku_observed
  !insertmacro MokuReadHostIdentity
  StrCpy $MokuIdentity $3
  !insertmacro MokuHashHost
  System::Call 'kernel32::CloseHandle(p r2) i.r0'
  StrCmp $0 0 0 moku_observed
  StrCpy $3 ""
  moku_observed:
FunctionEnd

!macro MokuRecord index kind relative path expected
  StrCpy $0 "$INSTDIR\${path}"
  Call MokuObserveFile
  StrCmp $MokuIdentity "" moku_registration_failed
  StrCmp $3 "" moku_registration_failed
  !if "${expected}" != ""
    StrCmpS $3 "${expected}" 0 moku_registration_failed
  !endif
  !if "${kind}" == "host"
    StrCmpS $MokuIdentity $MokuInstalledHost 0 moku_registration_failed
  !endif
  StrCpy $1 "$MokuGeneration|${kind}|${relative}|$MokuIdentity|$3|$MokuPrior${index}"
  ClearErrors
  !insertmacro MokuExpect "MokuFile.${index}" "$1"
  WriteRegStr SHCTX "${UNINSTKEY}" "MokuFile.${index}" "$1"
  IfErrors moku_registration_failed
  ReadRegStr $0 SHCTX "${UNINSTKEY}" "MokuFile.${index}"
  StrCmpS $0 $1 0 moku_registration_failed
!macroend

Var MokuInstalledHost
!macro NSIS_HOOK_PREINSTALL
  !ifdef MOKU_ISOLATED_BUILD
    !define MOKU_MODE isolated
  !else
    !define MOKU_MODE release
  !endif
  !tempfile MOKU_INPUTS
  !execute 'node "${MOKU_MANIFEST}" prepare "${__FILEDIR__}\${__FILE__}" "${MOKU_INPUTS}" ${MOKU_MODE}' = 0
  !include "${MOKU_INPUTS}"
  !delfile "${MOKU_INPUTS}"
  !finalize 'node "${MOKU_MANIFEST}" finalize "${__FILEDIR__}\${__FILE__}" "%1" ${MOKU_MODE} ${MOKU_BUILD_ID} ${MOKU_MANIFEST_SHA}' = 0
  !if "${INSTALLMODE}" == "currentUser"
    Push $0
    Push $1
    Push $2
    Push $3
    !insertmacro MokuCheckRegistrationKey "${MANUPRODUCTKEY}"
    !insertmacro MokuCheckRegistrationKey "${UNINSTKEY}"
    Goto moku_access_ok
    moku_access_failed:
      MokuGuard::Release
      SetErrorLevel 73
      Abort "Cannot register ${PRODUCTNAME} for this user (HKCU\$0, error $3). Check account access or use the portable build."
    moku_access_ok:
    Pop $3
    Pop $2
    Pop $1
    Pop $0
  !endif
!macroend

; Check the actual results too. Access can change after the pre-install check.
!macro NSIS_HOOK_POSTINSTALL
  Push $0
  Push $2
  Push $3
  ; Bind each installation or upgrade to its actual file, including when a
  ; later registration check fails and the user needs the uninstaller.
  System::Call 'kernel32::CreateFileW(w "$INSTDIR\${MAINBINARYNAME}.exe", i 0x80, i 1, p 0, i 3, i 0x200000, p 0) p.r2'
  ${If} $2 P= -1
    Goto moku_registration_failed
  ${EndIf}
  !insertmacro MokuReadHostIdentity
  System::Call 'kernel32::CloseHandle(p r2) i.r0'
  StrCmp $0 0 moku_registration_failed
  StrCmp $3 "" moku_registration_failed
  StrCpy $MokuInstalledHost $3
  ClearErrors
  !insertmacro MokuExpect "MokuHostIdentity" "$3"
  WriteRegStr SHCTX "${UNINSTKEY}" "MokuHostIdentity" "$3"
  IfErrors moku_registration_failed
  ReadRegStr $0 SHCTX "${UNINSTKEY}" "MokuHostIdentity"
  StrCmpS $0 $3 0 moku_registration_failed
  Pop $3
  Pop $2
  ReadRegStr $0 SHCTX "${MANUPRODUCTKEY}" ""
  StrCmp $0 "$INSTDIR" 0 moku_registration_failed
  ReadRegStr $0 SHCTX "${UNINSTKEY}" "DisplayName"
  StrCmp $0 "${PRODUCTNAME}" 0 moku_registration_failed
  ReadRegStr $0 SHCTX "${UNINSTKEY}" "Publisher"
  StrCmp $0 "${MANUFACTURER}" 0 moku_registration_failed
  ReadRegStr $0 SHCTX "${UNINSTKEY}" "DisplayVersion"
  StrCmp $0 "${VERSION}" 0 moku_registration_failed
  ReadRegStr $0 SHCTX "${UNINSTKEY}" "MainBinaryName"
  StrCmp $0 "${MAINBINARYNAME}.exe" 0 moku_registration_failed
  ReadRegStr $0 SHCTX "${UNINSTKEY}" "InstallLocation"
  StrCmp $0 "$\"$INSTDIR$\"" 0 moku_registration_failed
  ReadRegStr $0 SHCTX "${UNINSTKEY}" "UninstallString"
  StrCmp $0 "$\"$INSTDIR\uninstall.exe$\"" 0 moku_registration_failed
  IfFileExists "$INSTDIR\uninstall.exe" moku_registration_ok
  moku_registration_failed:
    SetErrorLevel 74
    !insertmacro MokuUndo
    Abort "Registration of ${PRODUCTNAME} failed. Changes were rolled back. Check account access and retry."
  moku_registration_ok:
  ; HKCU scopes the instance to this user. Root identity + product distinguish
  ; installs. Only the last verified header publishes this generation of rows.
  Push $1
  Push $2
  Push $3
  System::Call 'ole32::CoCreateGuid(g .r0) i.r1'
  StrCmp $1 0 0 moku_registration_failed
  StrCmp $0 "" moku_registration_failed
  StrCpy $MokuGeneration $0
  System::Call 'kernel32::CreateFileW(w "$INSTDIR", i 0x80, i 7, p 0, i 3, i 0x2200000, p 0) p.r2'
  StrCmp $2 -1 moku_registration_failed
  !define MOKU_RECORD_DIRECTORY
  !insertmacro MokuReadHostIdentity
  !undef MOKU_RECORD_DIRECTORY
  System::Call 'kernel32::CloseHandle(p r2) i.r0'
  StrCmp $0 0 moku_registration_failed
  StrCmp $3 "" moku_registration_failed
  StrCpy $MokuRoot $3
  ClearErrors
  !insertmacro MokuExpect "MokuReceipt" "pending|$MokuGeneration"
  WriteRegStr SHCTX "${UNINSTKEY}" "MokuReceipt" "pending|$MokuGeneration"
  IfErrors moku_registration_failed
  !insertmacro MokuRecordFiles
  StrCpy $1 "v1|$MokuGeneration|${MOKU_MANIFEST_SHA}|${VERSION}|${MOKU_FILE_COUNT}|$MokuRoot"
  ClearErrors
  !insertmacro MokuExpect "MokuReceipt" "$1"
  WriteRegStr SHCTX "${UNINSTKEY}" "MokuReceipt" "$1"
  IfErrors moku_registration_failed
  ReadRegStr $0 SHCTX "${UNINSTKEY}" "MokuReceipt"
  StrCmpS $0 $1 0 moku_registration_failed
  Pop $3
  Pop $2
  Pop $1
  Pop $0
!macroend

; This expansion is confined to the uninstall section. Install and upgrade
; use the same file check but must never delete the existing host here.
!macro NSIS_HOOK_PREUNINSTALL
  !define MOKU_CHECK_UNINSTALL_DELETE
!macroend

; An empty key is still a leftover. Only ERROR_FILE_NOT_FOUND confirms removal.
!macro NSIS_HOOK_POSTUNINSTALL
  !ifndef MOKU_UNINSTALL_DELETE_CHECKED
    !error "Expected CheckIfAppIsRunning after NSIS_HOOK_PREUNINSTALL"
  !endif
  !if "${INSTALLMODE}" == "currentUser"
    Push $0
    Push $1
    Push $2
    StrCpy $0 0x0001 ; KEY_QUERY_VALUE
    !if "${ARCH}" == "x64"
      IntOp $0 $0 | 0x0100 ; KEY_WOW64_64KEY
    !endif
    System::Call 'advapi32::RegOpenKeyExW(p 0x80000001, w "${UNINSTKEY}", i 0, i r0, *p .r1) i.r2'
    ${If} $2 == 0
      System::Call 'advapi32::RegCloseKey(p r1)'
    ${EndIf}
    ${If} $2 != 2
      SetErrorLevel 76
      !insertmacro MokuUndo
      Abort "Cannot confirm removal of the ${PRODUCTNAME} uninstall entry (HKCU\${UNINSTKEY}, open result $2). Check account access before retrying."
    ${EndIf}
    Pop $2
    Pop $1
    Pop $0
  !endif
!macroend
