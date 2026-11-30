# Secure ProgressAnalyzer storage on Windows

This procedure covers setup and routine use of a BitLocker data volume for
production backup and isolated recovery. During fresh setup, use synthetic data only. Leave the
existing PostgreSQL 18 Windows service and the previous ProgressAnalyzer
synthetic cluster in place. Run each command separately, checking its result
before continuing. Function definitions can be pasted as a unit.

| Item | Configuration |
| --- | --- |
| Container | Dedicated VHDX on a host drive, recorded privately |
| Layout | Dynamically expanding VHDX, maximum 10 GiB, GPT, one NTFS data partition |
| Mount | Dedicated drive letter and volume label, recorded privately |
| Protection | Full BitLocker XTS-AES 256, password and recovery-password protectors, manual unlock |
| Directories | `Backups`, `Recovery`, `Manifests`, and `Logs` on the encrypted volume |
| Recovery | PostgreSQL 17.12, loopback only, dedicated port, SCRAM, TLS verify-full |

The operator completed the VHDX setup and confirmed off-volume recovery
password storage. Fresh setup passed synthetic verification before the
production recovery rehearsal. The existing recovery databases contain
the verified schema 011 recovery and migrated schema 012 rehearsal copies.
Preserve both and use separate empty targets for later rehearsals.
At operational acceptance close, PostgreSQL was stopped and the encrypted
volume was locked and independently verified detached. Use the launchers for
routine work and keep the [manual fallback](#5-test-lock-detach-attach-and-unlock)
available.

## Routine use

The launchers and their shared module live outside Git and the VHDX. Use an
ordinary PowerShell session for PostgreSQL and a separate administrator
Windows PowerShell session for storage. In each shell, resolve the approved
launcher directory from the private operator record. Run commands one at a
time and stop on a nonzero exit code. The execution policy argument applies
only to the new process.

```powershell
$PaTools = (Resolve-Path -LiteralPath (Read-Host 'Approved launcher directory')).Path
```

1. **Administrator.** Run Mount and enter the BitLocker password only at the
   masked prompt. Check the verified image, drive, filesystem, unlock state,
   protection, and encryption status.

   ```powershell
   powershell.exe -NoProfile -ExecutionPolicy RemoteSigned -File (Join-Path $PaTools 'Mount-PAStorage.ps1')
   ```

2. **Ordinary PowerShell.** Start the dedicated recovery cluster only when
   needed. Use a clean shell. The launcher uses the current-user DPAPI
   credential and verifies the pinned cluster, loopback address, and TLS.

   ```powershell
   powershell.exe -NoProfile -ExecutionPolicy RemoteSigned -File (Join-Path $PaTools 'Start-PARecovery.ps1')
   ```

3. **Ordinary PowerShell.** Finish recovery jobs and exit clients. Run Stop
   even if PostgreSQL already appears stopped. It verifies shutdown and
   the closed port and writes proof under the encrypted `Logs` directory.

   ```powershell
   powershell.exe -NoProfile -ExecutionPolicy RemoteSigned -File (Join-Path $PaTools 'Stop-PARecovery.ps1')
   ```

4. **Administrator.** Close Explorer windows and shells using the encrypted
   volume. Run Dismount after shutdown verification. The launcher locks
   BitLocker without forcing handles closed and checks the attachment state
   independently. Close any remaining users of the volume if locking fails.

   ```powershell
   powershell.exe -NoProfile -ExecutionPolicy RemoteSigned -File (Join-Path $PaTools 'Dismount-PAStorage.ps1')
   ```

5. **Administrator.** Independently verify detachment using the exact
   image path from the private operator record. Require `Attached: False`.
   Use the [manual fallback](#5-test-lock-detach-attach-and-unlock) if an
   unexpected state remains after investigating it.

   ```powershell
   $PaImagePath = (Resolve-Path -LiteralPath (Read-Host 'Verified dedicated VHDX path')).Path
   $PaImage = Get-DiskImage -ImagePath $PaImagePath -ErrorAction Stop
   if ($PaImage.ImagePath -ne $PaImagePath -or $PaImage.Attached -ne $false) { throw 'Independent check did not confirm detachment.' }
   $PaImage | Select-Object ImagePath,Attached
   ```

If the volume or cluster is intentionally recreated, verify its new identity
before updating the shared module.

### Launcher repairs and acceptance

- **Mount.** The confirmed cause was `Join-Path` evaluating the absent
  recovery drive during shared module import. The repaired module constructs
  paths without resolving that drive at import time. Mount verified the
  attached NTFS volume, unlocked state, protection On, and 100% encryption.
  A repeated mount succeeded without requesting the password again.
- **Dismount.** The original launcher reported detachment while a separate
  image query still reported attached. The original cause remains unconfirmed.
  The repaired launcher uses bounded independent attachment checks. The live
  independent query confirmed detached, and repeated dismount succeeded.
- **Validation.** All 39 simulated scenarios, both actual non-elevated
  checks, and all six live storage checks passed. Start verified PostgreSQL
  17.12, the dedicated loopback listener, TLS 1.3, and encrypted PGDATA.
  Repeated Start returned the same process ID. Stop and repeated Stop
  confirmed clean shutdown and a closed port.

Full-volume encryption can grow even a dynamic VHDX close to its 10 GiB
maximum. NTFS metadata reduces usable space. Before a backup, compare
encrypted volume and host free space with the
archive, two expanded database copies including indexes, WAL and temporary
growth, logs, and the retained backups. If the budget does not fit, decide
on a different capacity before copying or restoring personal data.

Windows 10 Education supports BitLocker. The local Storage and BitLocker
cmdlets are present, and DiskPart is available. The Hyper-V New-VHD cmdlet
is absent on this workstation, so the procedure uses DiskPart only to
create the new file. [Windows BitLocker support](https://learn.microsoft.com/en-us/windows/security/operating-system-security/data-protection/bitlocker/) · [DiskPart virtual disk creation](https://learn.microsoft.com/en-us/previous-versions/windows/it-pro/windows-server-2012-r2-and-2012/gg252579(v=ws.11))

## 1. Check the host and protect the container directory

### Shared path and volume settings

Set these values in each shell that uses this guide. Use the privately
recorded values for an existing image. For a fresh setup, use a dedicated
empty host directory, a new VHDX path, and an unused drive letter.

```powershell
$ErrorActionPreference = 'Stop'
$PaLetter = (Read-Host 'Dedicated volume letter, without a colon').Trim().ToUpperInvariant()
if ($PaLetter -notmatch '^[A-Z]$') { throw 'Expected one drive letter.' }
$PaMount = "${PaLetter}:"
$PaVolumeRoot = "$PaMount\"
$PaLabel = Read-Host 'Expected encrypted volume label'
$PaCapacity = 10GB
```

In the administrator shell, also resolve the dedicated image path. Use the
fresh setup commands below only for a new image.

```powershell
$PaImageInput = Read-Host 'Absolute path of the dedicated VHDX'
if ($PaImageInput -notmatch '^[A-Za-z]:\\.+\.vhdx$') { throw 'Expected an absolute local VHDX path.' }
$PaImagePath = [IO.Path]::GetFullPath($PaImageInput)
$PaHome = Split-Path -Parent $PaImagePath
$PaHostRoot = [IO.Path]::GetPathRoot($PaImagePath)
```

In your ordinary Windows PowerShell, identify the operator SID. Use this SID
in the elevated session even if elevation requires a different admin account.

```powershell
[Security.Principal.WindowsIdentity]::GetCurrent().User.Value
Get-PSDrive -Name $PaLetter -ErrorAction SilentlyContinue
[IO.DriveInfo]::GetDrives() | Where-Object Name -eq $PaVolumeRoot
```

In an **administrator Windows PowerShell** console, set these variables and
repeat the letter checks. An elevated session can see a different set of
mapped drives. For fresh setup, if you see the selected letter in either session, choose a different
unused letter before adapting the whole procedure.

```powershell
$PaOperatorSid = [Security.Principal.SecurityIdentifier]::new((Read-Host 'Intended operator SID from ordinary PowerShell'))
$PaPrivateSids = @($PaOperatorSid.Value,'S-1-5-18','S-1-5-32-544')
Get-PSDrive -Name $PaLetter -ErrorAction SilentlyContinue
Get-Partition -DriveLetter $PaLetter -ErrorAction SilentlyContinue
Get-Volume -DriveLetter $PaLetter -ErrorAction SilentlyContinue
[IO.DriveInfo]::GetDrives() | Where-Object Name -eq $PaVolumeRoot
(Get-Item -LiteralPath $PaHome -Force) | Select-Object FullName,Attributes
[IO.DriveInfo]::new($PaHostRoot).AvailableFreeSpace
Get-Acl -LiteralPath $PaHostRoot | Format-List Owner,AccessToString
Get-Acl -LiteralPath $PaHome | Format-List Owner,AreAccessRulesProtected,AccessToString
if (Test-Path -LiteralPath $PaImagePath) { throw 'The proposed VHDX already exists. Stop.' }
if (@(Get-ChildItem -LiteralPath $PaHome -Force).Count) { throw 'The proposed container directory is not empty. Stop and review its contents privately.' }
if (((Get-Item -LiteralPath $PaHome -Force).Attributes -band [IO.FileAttributes]::ReparsePoint) -ne 0) { throw 'The container directory is a reparse point. Stop.' }
```

The directory was empty and inherited broad access at preflight. The
following changes the ACL on the dedicated directory only.
It gives the intended operator, SYSTEM and built-in Administrators access.
It preserves existing deny rules. Verify the SID and exclusive use of this
empty directory before running it.
Inspect whether broad principals have Delete subfolders and files on the host parent.
If they do, choose an already protected parent rather than changing the drive's
ACL. Access on the parent can affect whether a child can be removed or renamed.

During the completed setup, the operator used `icacls` to remove the broad
allow entries and preserve the original deny rule. For a fresh setup, use
the equivalent guarded ACL steps below or the approved `icacls` procedure.
Re-read the ACL afterward. Keep the operator, SYSTEM and Administrators
entries and preserve existing deny entries.

```powershell
function Set-PAPrivateAcl([string]$Path) {
    if ($Path -notin $PaHome,$PaVolumeRoot) { throw 'Only the dedicated container folder and verified virtual volume root are allowed.' }
    if ($Path -eq $PaVolumeRoot) { Assert-PAMount }
    if ($Path -eq $PaHome -and @(Get-ChildItem -LiteralPath $PaHome -Force).Count) { throw 'Apply the container ACL only while its directory is empty.' }
    $PaItem = Get-Item -LiteralPath $Path -Force
    if (($PaItem.Attributes -band [IO.FileAttributes]::ReparsePoint) -ne 0) { throw 'Refusing an ACL change on a reparse point.' }
    $PaAcl = Get-Acl -LiteralPath $Path
    $PaSidType = [Security.Principal.SecurityIdentifier]
    $PaInheritedDenies = @($PaAcl.GetAccessRules($false, $true, $PaSidType) | Where-Object AccessControlType -eq 'Deny')
    $PaAcl.SetAccessRuleProtection($true, $false)
    foreach ($PaRule in @($PaAcl.GetAccessRules($true, $false, $PaSidType) | Where-Object AccessControlType -eq 'Allow')) { $PaAcl.RemoveAccessRuleSpecific($PaRule) }
    foreach ($PaDeny in $PaInheritedDenies) {
        $PaAcl.AddAccessRule([Security.AccessControl.FileSystemAccessRule]::new($PaDeny.IdentityReference, $PaDeny.FileSystemRights, $PaDeny.InheritanceFlags, $PaDeny.PropagationFlags, $PaDeny.AccessControlType))
    }
    $PaInheritance = [Security.AccessControl.InheritanceFlags]::None
    if ($PaItem.PSIsContainer) {
        $PaInheritance = [Security.AccessControl.InheritanceFlags]'ContainerInherit, ObjectInherit'
    }
    foreach ($PaSid in $PaPrivateSids) {
        $PaPrincipal = [Security.Principal.SecurityIdentifier]::new($PaSid)
        $PaRule = [Security.AccessControl.FileSystemAccessRule]::new($PaPrincipal, [Security.AccessControl.FileSystemRights]::FullControl, $PaInheritance, [Security.AccessControl.PropagationFlags]::None, [Security.AccessControl.AccessControlType]::Allow)
        $PaAcl.AddAccessRule($PaRule)
    }
    $PaResultRules = @($PaAcl.GetAccessRules($true, $true, [Security.Principal.SecurityIdentifier]))
    if (@($PaResultRules | Where-Object { $_.AccessControlType -eq 'Allow' -and $_.IdentityReference.Value -notin $PaPrivateSids }).Count) { throw 'The proposed ACL still allows an unexpected principal.' }
    Set-Acl -LiteralPath $Path -AclObject $PaAcl
}

function Test-PAPrivateAcl([string]$Path, [switch]$Protected) {
    $PaAcl = Get-Acl -LiteralPath $Path
    $PaAclOwner = $PaAcl.GetOwner([Security.Principal.SecurityIdentifier]).Value
    $PaRules = @($PaAcl.GetAccessRules($true, $true, [Security.Principal.SecurityIdentifier]))
    $PaUnexpected = @($PaRules | Where-Object { $_.AccessControlType -eq 'Allow' -and $_.IdentityReference.Value -notin $PaPrivateSids })
    $PaFullControl = @($PaRules | Where-Object { $_.AccessControlType -eq 'Allow' -and ($_.FileSystemRights -band [Security.AccessControl.FileSystemRights]::FullControl) -eq [Security.AccessControl.FileSystemRights]::FullControl -and -not ($_.PropagationFlags -band [Security.AccessControl.PropagationFlags]::InheritOnly) })
    $PaMissing = @($PaPrivateSids | Where-Object { $_ -notin $PaFullControl.IdentityReference.Value })
    if ($PaAclOwner -notin $PaPrivateSids -or $PaUnexpected.Count -or $PaMissing.Count -or ($Protected -and -not $PaAcl.AreAccessRulesProtected)) { throw "Unexpected owner or ACL on $Path." }
    $PaAcl | Format-List Path,Owner,AreAccessRulesProtected,AccessToString
}
```

```powershell
Set-PAPrivateAcl $PaHome
Test-PAPrivateAcl $PaHome -Protected
```

## 2. Create and identify the VHDX before partitioning

Immediately before creation, reconfirm that the selected letter is unused
and the VHDX path does not exist. Generate the exact command privately.
Start DiskPart, enter the generated command, and then enter `exit`. Verify
that the virtual disk file was successfully created.

```powershell
if (Test-Path -LiteralPath $PaImagePath) { throw 'The proposed VHDX already exists. Stop.' }
('create vdisk file="{0}" maximum=10240 type=expandable' -f $PaImagePath)
diskpart.exe
```

Back in PowerShell, verify that the new file inherited the protected ACL.
Mount that exact image with no automatic letter for this first attach. The
functions below re-derive the disk and partition from the image path. They
refuse any system or boot disk, non-virtual bus, wrong capacity, wrong
partition or occupied drive letter.

```powershell
Get-Item -LiteralPath $PaImagePath | Select-Object FullName,Length
Test-PAPrivateAcl $PaImagePath
Mount-DiskImage -ImagePath $PaImagePath -Access ReadWrite -NoDriveLetter | Out-Null
```

```powershell
function Get-PAVirtualDisk {
    $PaFile = Get-Item -LiteralPath $PaImagePath -Force
    if ($PaFile.PSIsContainer -or $PaFile.FullName -ne $PaImagePath -or ($PaFile.Attributes -band [IO.FileAttributes]::ReparsePoint)) { throw 'Unexpected VHDX file identity.' }
    $PaImage = Get-DiskImage -ImagePath $PaImagePath
    if (-not $PaImage.Attached -or $PaImage.ImagePath -ne $PaImagePath) { throw 'Only the exact attached ProgressAnalyzer VHDX is allowed.' }
    $PaDisks = @($PaImage | Get-Disk)
    if ($PaDisks.Count -ne 1) { throw 'The VHDX did not map to exactly one disk.' }
    $PaDisk = $PaDisks[0]
    if ($PaDisk.BusType -ne 'File Backed Virtual' -or $PaDisk.Size -ne $PaCapacity -or $PaDisk.IsSystem -or $PaDisk.IsBoot -or $PaDisk.IsOffline -or $PaDisk.IsReadOnly) { throw 'The target failed the virtual disk identity check.' }
    $PaDisk
}

function Get-PADataPartition {
    $PaDisk = Get-PAVirtualDisk
    if ($PaDisk.PartitionStyle -ne 'GPT') { throw 'The target is not the expected GPT virtual disk.' }
    $PaParts = @(Get-Partition -DiskNumber $PaDisk.Number | Where-Object { $_.GptType -eq '{ebd0a0a2-b9e5-4433-87c0-68b6b72699c7}' })
    if ($PaParts.Count -ne 1) { throw 'Expected exactly one basic data partition on the ProgressAnalyzer VHDX.' }
    $PaParts[0]
}

function Assert-PAMount {
    $PaPart = Get-PADataPartition
    $PaByLetter = @(Get-Partition -DriveLetter $PaLetter -ErrorAction Stop)
    if ($PaByLetter.Count -ne 1 -or $PaPart.DriveLetter -ne $PaLetter -or $PaByLetter[0].DiskNumber -ne $PaPart.DiskNumber -or $PaByLetter[0].PartitionNumber -ne $PaPart.PartitionNumber) { throw 'The selected letter does not identify the exact VHDX data partition.' }
}

function Assert-PAFreeLetter {
    $PaExistingPart = Get-Partition -DriveLetter $PaLetter -ErrorAction SilentlyContinue
    $PaExistingVolume = Get-Volume -DriveLetter $PaLetter -ErrorAction SilentlyContinue
    $PaExistingDrive = Get-PSDrive -Name $PaLetter -ErrorAction SilentlyContinue
    $PaMapped = [IO.DriveInfo]::GetDrives() | Where-Object Name -eq $PaVolumeRoot
    if ($PaExistingPart -or $PaExistingVolume -or $PaExistingDrive -or $PaMapped) { throw 'The selected drive letter is occupied. Stop.' }
}
```

First inspect the image-to-disk mapping. The disk must be RAW and 10 GiB, with
a file-backed virtual bus. If any helper throws, stop. A disk number may
change after reattach. Never substitute a number from a general disk listing.
The partition and formatting commands below consume only the image-derived
object. Confirm that the displayed target is the expected virtual disk at
each confirmation prompt. [Mount-DiskImage](https://learn.microsoft.com/en-us/powershell/module/storage/mount-diskimage) · [Get-DiskImage to Get-Disk mapping](https://learn.microsoft.com/en-us/powershell/module/storage/get-diskimage)

```powershell
Get-DiskImage -ImagePath $PaImagePath | Format-List ImagePath,DevicePath,Attached
Get-PAVirtualDisk | Format-List Number,FriendlyName,BusType,Size,PartitionStyle,IsBoot,IsSystem
Assert-PAFreeLetter
$PaRawDisk = Get-PAVirtualDisk
if ($PaRawDisk.PartitionStyle -ne 'RAW' -or $PaRawDisk.NumberOfPartitions -ne 0) { throw 'Refusing to initialize a disk that is not new and RAW.' }
Initialize-Disk -InputObject $PaRawDisk -PartitionStyle GPT -Confirm
Assert-PAFreeLetter
$PaGptDisk = Get-PAVirtualDisk
if ($PaGptDisk.PartitionStyle -ne 'GPT' -or @(Get-Partition -DiskNumber $PaGptDisk.Number -ErrorAction SilentlyContinue | Where-Object { $_.GptType -ne '{e3c9e316-0b5c-4db8-817d-f92df00215ae}' }).Count) { throw 'Expected a newly initialized GPT disk with no data partitions.' }
New-Partition -InputObject $PaGptDisk -UseMaximumSize -DriveLetter $PaLetter
Assert-PAMount
$PaPart = Get-PADataPartition
$PaNewVolume = Get-Volume -Partition $PaPart
if ($null -eq $PaNewVolume) { throw 'Expected an identifiable data partition.' }
if ($PaNewVolume.FileSystem -in '',$null,'RAW','Unknown') { Format-Volume -Partition $PaPart -FileSystem NTFS -NewFileSystemLabel $PaLabel -Confirm | Out-Null }
if ((Get-Volume -Partition $PaPart).FileSystem -ne 'NTFS') { throw 'Expected NTFS on the confirmed VHDX partition.' }
$PaNewVolume = Get-Volume -Partition $PaPart
if ($PaNewVolume.FileSystemLabel -ne $PaLabel) { Set-Volume -InputObject $PaNewVolume -NewFileSystemLabel $PaLabel }
Assert-PAMount
Get-Volume -DriveLetter $PaLetter | Select-Object DriveLetter,FileSystem,FileSystemLabel,Size,SizeRemaining
```

Windows formatted the new partition through its graphical prompt during the
completed setup. If the verified partition is already NTFS, skip formatting.
Expect the selected drive letter, NTFS, and the privately recorded label. Apply the restricted
root ACL before using the volume. The four named directories inherit that
ACL when created later.

```powershell
Set-PAPrivateAcl $PaVolumeRoot
Test-PAPrivateAcl $PaVolumeRoot -Protected
```

## 3. Enable BitLocker and preserve the recovery password

Use a strong, unique password generated in your approved password vault.
Run this privately. The password prompt masks input. The BitLocker commands
suppress unfiltered volume output because a protector can contain the recovery
password. If policy requires organizational escrow or rejects XTS-AES 256 or
password protectors, stop and follow the policy through the approved channel.
On this machine `Enable-BitLocker -Confirm` repeatedly prompted during its
internal steps. After verifying the VHDX and explicitly confirming the target,
`-Confirm:$false` completed successfully. Use that switch only for this
verified volume.

```powershell
Assert-PAMount
$PaVolume = Get-Volume -DriveLetter $PaLetter
if ($PaVolume.FileSystem -ne 'NTFS' -or $PaVolume.FileSystemLabel -ne $PaLabel) { throw 'Unexpected BitLocker target.' }
$PaBitState = Get-BitLockerVolume -MountPoint $PaMount
if ($PaBitState.VolumeStatus -ne 'FullyDecrypted' -or $PaBitState.ProtectionStatus -ne 'Off' -or @($PaBitState.KeyProtector | Where-Object { $_ }).Count) { throw 'Expected a new unprotected volume. Inspect existing protectors privately.' }
if ((Read-Host "Type $PaMount to enable BitLocker on the verified VHDX") -cne $PaMount) { throw "The operator did not confirm the selected volume." }
$PaUnlockSecret = Read-Host 'New ProgressAnalyzer BitLocker password' -AsSecureString
try { Enable-BitLocker -MountPoint $PaMount -EncryptionMethod XtsAes256 -PasswordProtector -Password $PaUnlockSecret -Confirm:$false | Out-Null } finally { $PaUnlockSecret.Dispose(); Remove-Variable PaUnlockSecret }
Assert-PAMount
if ((Get-BitLockerVolume -MountPoint $PaMount).AutoUnlockEnabled) { Disable-BitLockerAutoUnlock -MountPoint $PaMount -Confirm | Out-Null }
```

Add one recovery password protector once. The private Windows dialog displays
only the newly generated recovery password. Manually enter it in the approved
vault or write it on paper for secure offline storage. Keep it off the VHDX
and independently accessible if this PC fails. Do not copy it to the clipboard,
take a screenshot, print it from this session, or enter it in PowerShell history.
If the dialog or the vault is unavailable, stop. Do not repeat the add command
when the protector already exists. The operator observed that the cmdlet can
write the recovery password to its warning stream even when its result is
assigned to a variable. The command below suppresses display of that one
warning stream and retains the result only in memory for the private dialog.
It leaves all audit policies in place. If the workstation records sensitive
streams or GUI output, use the organization's approved private BitLocker
escrow procedure. Do not disable mandatory recording or audit policies.
[Microsoft BitLocker recovery management](https://learn.microsoft.com/en-us/windows/security/operating-system-security/data-protection/bitlocker/operations-guide) · [Recovery protector result](https://learn.microsoft.com/en-us/powershell/module/bitlocker/add-bitlockerkeyprotector)

```powershell
Assert-PAMount
Add-Type -AssemblyName System.Windows.Forms
if ((Get-BitLockerVolume -MountPoint $PaMount).KeyProtector.KeyProtectorType -contains 'RecoveryPassword') { throw 'A recovery protector already exists. Verify its vault entry instead of adding another.' }
try {
    $PaProtected = Add-BitLockerKeyProtector -MountPoint $PaMount -RecoveryPasswordProtector -Confirm -WarningAction SilentlyContinue
    $PaRecovery = @($PaProtected.KeyProtector | Where-Object KeyProtectorType -eq 'RecoveryPassword')
    if ($PaRecovery.Count -ne 1 -or $PaRecovery[0].RecoveryPassword -notmatch '^\d{6}(-\d{6}){7}$') { throw 'The recovery protector could not be verified. Stop and inspect it privately.' }
    [void][System.Windows.Forms.MessageBox]::Show($PaRecovery[0].RecoveryPassword, 'ProgressAnalyzer recovery password — record privately')
} finally {
    Remove-Variable PaProtected,PaRecovery -ErrorAction SilentlyContinue
}
```

Wait for full encryption. Recheck using only the fields below. Accept the
volume only when VolumeStatus is FullyEncrypted, EncryptionPercentage is 100,
ProtectionStatus is On, EncryptionMethod is XtsAes256, automatic unlock is
disabled or unset, and both Password and RecoveryPassword protector types
are present. Confirm the off-volume vault entry as a separate check.

```powershell
Assert-PAMount
Get-BitLockerVolume -MountPoint $PaMount | Select-Object MountPoint,VolumeStatus,EncryptionPercentage,ProtectionStatus,EncryptionMethod,AutoUnlockEnabled,LockStatus
(Get-BitLockerVolume -MountPoint $PaMount).KeyProtector | Select-Object -ExpandProperty KeyProtectorType
```

## 4. Create folders and verify effective access

Create the four top-level directories once protection is On. Their children
inherit the restricted root ACL. Access checks cover inherited ACEs as well
as explicit ones. Check the host folder and the VHDX file too.

```powershell
Assert-PAMount
$PaState = Get-BitLockerVolume -MountPoint $PaMount
if ($PaState.VolumeStatus -ne 'FullyEncrypted' -or $PaState.EncryptionPercentage -ne 100 -or $PaState.ProtectionStatus -ne 'On' -or $PaState.EncryptionMethod -ne 'XtsAes256' -or $PaState.AutoUnlockEnabled -or $PaState.LockStatus -ne 'Unlocked') { throw 'The volume is not ready for storage.' }
if (@('Password','RecoveryPassword' | Where-Object { $_ -notin $PaState.KeyProtector.KeyProtectorType }).Count) { throw 'A required protector is missing.' }
New-Item -ItemType Directory -Path (Join-Path $PaVolumeRoot 'Backups')
New-Item -ItemType Directory -Path (Join-Path $PaVolumeRoot 'Recovery')
New-Item -ItemType Directory -Path (Join-Path $PaVolumeRoot 'Manifests')
New-Item -ItemType Directory -Path (Join-Path $PaVolumeRoot 'Logs')
Test-PAPrivateAcl $PaHome -Protected
Test-PAPrivateAcl $PaImagePath
Test-PAPrivateAcl $PaVolumeRoot -Protected
Test-PAPrivateAcl (Join-Path $PaVolumeRoot 'Backups')
Test-PAPrivateAcl (Join-Path $PaVolumeRoot 'Recovery')
Test-PAPrivateAcl (Join-Path $PaVolumeRoot 'Manifests')
Test-PAPrivateAcl (Join-Path $PaVolumeRoot 'Logs')
```

In File Explorer **Properties → Security → Advanced → Effective Access**,
check the intended Windows operator and an ordinary account outside the
allowed groups. The operator needs read, write and modify access. The ordinary
account should lack read or modify access to the VHDX and the data directories.
Check delete access via the host parent as well. Effective rights depend on
group membership. Administrators and SYSTEM have authorized access and can
change or take ownership of local objects. In ordinary PowerShell, verify the
operator can create a non-sensitive file in the new volume.

```powershell
New-Item -ItemType File -Path (Join-Path $PaVolumeRoot 'Logs\operator-access-check.txt')
Get-Item -LiteralPath (Join-Path $PaVolumeRoot 'Logs\operator-access-check.txt') | Select-Object Name,Length
```

## 5. Test lock, detach, attach and unlock

For a fresh setup, test the round trip before putting personal data on the
volume. For routine use, set the [shared values](#shared-path-and-volume-settings)
and load only the helper definitions from sections 1 and 2. Set
`$PaOperatorSid` and `$PaPrivateSids` from the first two lines of the
administrator preflight block for the ACL checks. Skip creation, formatting,
and ACL modification on the existing image.

### Lock and verify detachment

After each recovery session, exit clients, verify shutdown and the closed
recovery port in section 7, and close Explorer windows and shells rooted on
the encrypted volume. Use administrator PowerShell for the remaining steps.
If locking fails due to open handles, close the holders before retrying.
Never force-dismount an active database.
[Microsoft Lock-BitLocker](https://learn.microsoft.com/en-us/powershell/module/bitlocker/lock-bitlocker)

```powershell
Set-Location -LiteralPath (Join-Path $env:SystemDrive '\')
Assert-PAMount
if ((Get-BitLockerVolume -MountPoint $PaMount).LockStatus -ne 'Locked') { Lock-BitLocker -MountPoint $PaMount -Confirm | Out-Null }
if ((Get-BitLockerVolume -MountPoint $PaMount).LockStatus -ne 'Locked') { throw 'Verify BitLocker is locked before detaching.' }
Assert-PAMount
Dismount-DiskImage -ImagePath $PaImagePath -Confirm
$PaDetachedImage = Get-DiskImage -ImagePath $PaImagePath
if ($PaDetachedImage.ImagePath -ne $PaImagePath -or $PaDetachedImage.Attached -ne $false) { throw 'Independent check did not confirm detachment.' }
$PaDetachedImage | Select-Object ImagePath,Attached
```

Stop here when shutting down. A locked BitLocker volume and a detached
VHDX are separate checks. The independent image check must report
`Attached: False`.

### Attach and unlock

Use this block for routine access or to finish the fresh setup test. Verify
the exact host file and ACL before attaching it. When Windows assigns a
different letter, re-derive the partition from the image and check the
desired letter before setting it.

```powershell
$PaFile = Get-Item -LiteralPath $PaImagePath -Force
if ($PaFile.PSIsContainer -or $PaFile.FullName -ne $PaImagePath -or ($PaFile.Attributes -band [IO.FileAttributes]::ReparsePoint)) { throw 'Unexpected VHDX file identity.' }
Test-PAPrivateAcl $PaImagePath
if (-not (Get-DiskImage -ImagePath $PaImagePath).Attached) {
    Assert-PAFreeLetter
    Mount-DiskImage -ImagePath $PaImagePath -Access ReadWrite | Out-Null
}
$PaPart = Get-PADataPartition
if ($PaPart.DriveLetter -ne $PaLetter) { Assert-PAFreeLetter; Set-Partition -InputObject $PaPart -NewDriveLetter $PaLetter -Confirm }
Assert-PAMount
$PaRemountState = Get-BitLockerVolume -MountPoint $PaMount
if ($PaRemountState.LockStatus -ne 'Locked' -or $PaRemountState.AutoUnlockEnabled) { throw 'The volume did not remain locked after reattach.' }
$PaUnlockSecret = Read-Host 'ProgressAnalyzer BitLocker password' -AsSecureString
try { Unlock-BitLocker -MountPoint $PaMount -Password $PaUnlockSecret | Out-Null } finally { $PaUnlockSecret.Dispose(); Remove-Variable PaUnlockSecret }
Assert-PAMount
$PaVolume = Get-Volume -DriveLetter $PaLetter
if ($PaVolume.FileSystem -ne 'NTFS' -or $PaVolume.FileSystemLabel -ne $PaLabel) { throw 'Unexpected volume filesystem or label.' }
$PaBitState = Get-BitLockerVolume -MountPoint $PaMount
if ($PaBitState.LockStatus -ne 'Unlocked' -or $PaBitState.ProtectionStatus -ne 'On' -or $PaBitState.VolumeStatus -ne 'FullyEncrypted' -or $PaBitState.EncryptionPercentage -ne 100 -or $PaBitState.EncryptionMethod -ne 'XtsAes256' -or $PaBitState.AutoUnlockEnabled) { throw 'Unexpected BitLocker protection state.' }
$PaBitState | Select-Object LockStatus,ProtectionStatus,VolumeStatus,EncryptionPercentage,EncryptionMethod,AutoUnlockEnabled
Test-PAPrivateAcl $PaVolumeRoot -Protected
Test-PAPrivateAcl (Join-Path $PaVolumeRoot 'Backups')
```

The operator observed `ProtectionStatus: Unknown` while locked. Check
`LockStatus` before unlocking and confirm full protection afterward.

Optionally validate the stored recovery password before loading personal data.
Lock the volume again, then use File Explorer's BitLocker **More options → Enter
recovery key** screen privately. Accept only if the same volume unlocks.
Keep the vault copy separate. Use the password for routine unlocking.

## 6. Initialize the encrypted recovery cluster

Run PostgreSQL in **ordinary Windows PowerShell as the intended operator**
after the administrator verifies the unlocked mount. Open a clean terminal
with no production credentials. Leave the existing service and the previous
synthetic cluster stopped or running as found. If the dedicated port is
occupied, stop and verify what owns it. Never displace another instance.

```powershell
$ErrorActionPreference = 'Stop'
$PaPgBin = (Resolve-Path -LiteralPath (Read-Host 'Verified portable PostgreSQL bin directory')).Path
$PaPgData = (Join-Path $PaVolumeRoot 'Recovery\PostgreSQL17\data')
$PaPgLog = (Join-Path $PaVolumeRoot 'Logs\postgres-recovery-17.log')
$PaTls = (Join-Path $PaVolumeRoot 'Recovery\TLS')
$PaScratch = (Join-Path $PaVolumeRoot 'Recovery\Temp')
$PaPort = [int](Read-Host 'Dedicated loopback recovery port')
$PaOwner = Read-Host 'Dedicated local recovery role'
if (@(Get-ChildItem Env: | Where-Object { $_.Name -match '^(PG|DATABASE_URL$|PA_SOURCE_DATABASE_URL$)' }).Count) { throw 'Open a clean recovery shell without database settings.' }
if (Test-Path -LiteralPath $PaPgData) { throw 'Use the startup procedure for an existing cluster. Never reinitialize it.' }
if (Test-Path -LiteralPath $PaTls) { throw 'The local TLS directory already exists. Verify and reuse the approved certificate rather than overwriting it.' }
if ([System.Net.NetworkInformation.IPGlobalProperties]::GetIPGlobalProperties().GetActiveTcpListeners().Port -contains $PaPort) { throw 'The recovery port is occupied.' }
(Get-Item -LiteralPath (Join-Path $PaVolumeRoot 'Recovery') -Force) | Select-Object FullName,Attributes
& (Join-Path $PaPgBin 'postgres.exe') --version
if ($LASTEXITCODE -ne 0) { throw 'The portable PostgreSQL binary is unavailable.' }
New-Item -ItemType Directory -Path (Join-Path $PaVolumeRoot 'Recovery\PostgreSQL17')
New-Item -ItemType Directory -Path $PaTls
New-Item -ItemType Directory -Path $PaScratch
$PaOriginalTemp = $env:TEMP
$PaOriginalTmp = $env:TMP
$env:TEMP = $PaScratch
$env:TMP = $PaScratch
```

Verify no reparse point redirects the recovery subdirectories off the encrypted volume. Use a
unique password for this recovery instance and keep it in the approved vault.
Prompts are masked. The separate older cluster and its credentials remain
unchanged. Do not use production credentials for the lab. [PostgreSQL initdb](https://www.postgresql.org/docs/17/app-initdb.html)

```powershell
& (Join-Path $PaPgBin 'initdb.exe') -D $PaPgData --username $PaOwner --auth=scram-sha-256 --encoding=UTF8 --no-locale --pwprompt
if ($LASTEXITCODE -ne 0 -or (Get-Content -LiteralPath (Join-Path $PaPgData 'PG_VERSION') -Raw).Trim() -ne '17') { throw 'New recovery cluster initialization failed.' }
```

Generate a separate, self-signed loopback certificate. The explicit OpenSSL
configuration avoids the inherited OpenSSL config path. The certificate
includes an IP SAN for 127.0.0.1. The trusted certificate and its private key
remain under the encrypted TLS directory. Renew before expiration and verify
the replacement certificate before using the cluster again.

```powershell
$PaOpenSsl = (Resolve-Path -LiteralPath (Read-Host 'Approved OpenSSL executable')).Path
$PaOpenConfig = Join-Path $PaTls 'openssl.cnf'
$PaCert = Join-Path $PaTls 'server.crt'
$PaKey = Join-Path $PaTls 'server.key'
if ((Test-Path -LiteralPath $PaOpenConfig) -or (Test-Path -LiteralPath $PaCert) -or (Test-Path -LiteralPath $PaKey)) { throw 'Refusing to overwrite TLS material.' }
Set-Content -LiteralPath $PaOpenConfig -Encoding Ascii -Value '[req]','distinguished_name = dn','[dn]'
& $PaOpenSsl req -config $PaOpenConfig -x509 -newkey rsa:3072 -nodes -days 90 -subj '/CN=127.0.0.1' -addext 'subjectAltName=IP:127.0.0.1' -addext 'basicConstraints=critical,CA:TRUE' -keyout $PaKey -out $PaCert
if ($LASTEXITCODE -ne 0) { throw 'Loopback TLS certificate generation failed.' }
& $PaOpenSsl x509 -in $PaCert -noout -dates -ext subjectAltName
Get-Acl -LiteralPath $PaKey | Format-List Owner,AccessToString
```

Apply these settings only to the freshly initialized cluster on the encrypted volume. Replace
its HBA rules so only TLS TCP connections on loopback can authenticate as
the recovery owner. Do not create external tablespaces, move WAL, or point
logging or archive commands outside the encrypted volume. PostgreSQL query temporary files
use the default database tablespace on the encrypted volume. Native program scratch uses the
process TEMP and TMP set above. [PostgreSQL TLS configuration](https://www.postgresql.org/docs/17/ssl-tcp.html)

```powershell
$PaHba = Join-Path $PaPgData 'pg_hba.conf'
$PaConfig = Join-Path $PaPgData 'postgresql.conf'
$PaConfigCert = $PaCert.Replace('\','/').Replace("'","''")
$PaConfigKey = $PaKey.Replace('\','/').Replace("'","''")
Set-Content -LiteralPath $PaHba -Encoding Ascii -Value "hostssl all $PaOwner 127.0.0.1/32 scram-sha-256"
Add-Content -LiteralPath $PaConfig -Encoding Ascii -Value "listen_addresses = '127.0.0.1'","port = $PaPort","ssl = on","ssl_cert_file = '$PaConfigCert'","ssl_key_file = '$PaConfigKey'","password_encryption = 'scram-sha-256'","temp_tablespaces = ''","archive_mode = off","log_statement = 'none'"
```

## 7. Start, validate and stop the recovery cluster

Use these startup commands for both first use and future rehearsals. The
commands below reuse the existing cluster without initializing it. Recheck
BitLocker protection and the VHDX identity in the elevated
session first. Verify there are no production database settings in the
ordinary recovery shell. Use an ordinary console, with startup output
directed to the recovery log. [PostgreSQL pg_ctl](https://www.postgresql.org/docs/17/app-pg-ctl.html)

The initialized cluster uses a dedicated random password protected by
Windows CurrentUser DPAPI on the encrypted volume. Use the same ordinary Windows account.
The following wrapper gives the local client a process-only credential
and removes it after each command. A manual fresh setup may instead prompt
for its vault entry. The DPAPI envelope is specific to this Windows account
and machine. It is separate from the BitLocker recovery password and all
production credentials.

```powershell
function Invoke-PARecoveryTool([string]$Program, [string[]]$PaArgs) {
    $PaCredentialFile = (Join-Path $PaVolumeRoot 'Recovery\PostgreSQL17\local-owner.dpapi')
    if ($env:PGPASSWORD -or $env:PGHOSTADDR -or $env:PGSERVICE -or $env:PA_SOURCE_DATABASE_URL) { throw 'Clear inherited database settings first.' }
    if (Test-Path -LiteralPath $PaCredentialFile -PathType Leaf) {
        $PaSecret = ConvertTo-SecureString ((Get-Content -LiteralPath $PaCredentialFile -Raw).Trim())
    } else {
        $PaSecret = Read-Host 'Dedicated local recovery password' -AsSecureString
    }
    try {
        $env:PGPASSWORD = [Net.NetworkCredential]::new('', $PaSecret).Password
        & $Program @PaArgs
        if ($LASTEXITCODE -ne 0) { throw 'Dedicated recovery client failed.' }
    } finally {
        Remove-Item Env:PGPASSWORD -ErrorAction SilentlyContinue
        $PaSecret.Dispose()
    }
}
```

```powershell
$PaPgBin = (Resolve-Path -LiteralPath (Read-Host 'Verified portable PostgreSQL bin directory')).Path
$PaPgData = (Join-Path $PaVolumeRoot 'Recovery\PostgreSQL17\data')
$PaPgLog = (Join-Path $PaVolumeRoot 'Logs\postgres-recovery-17.log')
$PaScratch = (Join-Path $PaVolumeRoot 'Recovery\Temp')
$PaPort = [int](Read-Host 'Dedicated loopback recovery port')
$PaOwner = Read-Host 'Dedicated local recovery role'
$PaCtl = Join-Path $PaPgBin 'pg_ctl.exe'
$PaPsql = Join-Path $PaPgBin 'psql.exe'
$PaCreatedb = Join-Path $PaPgBin 'createdb.exe'
$PaCert = (Join-Path $PaVolumeRoot 'Recovery\TLS\server.crt')
if ((Get-Content -LiteralPath (Join-Path $PaPgData 'PG_VERSION') -Raw).Trim() -ne '17' -or -not (Test-Path -LiteralPath $PaCert -PathType Leaf) -or -not (Test-Path -LiteralPath $PaScratch -PathType Container)) { throw 'Expected the initialized recovery cluster on the encrypted volume.' }
if (@(Get-ChildItem Env: | Where-Object { $_.Name -match '^(PG|DATABASE_URL$|PA_SOURCE_DATABASE_URL$)' }).Count) { throw 'Open a clean recovery shell without database settings.' }
if (-not (Test-Path Variable:PaOriginalTemp)) { $PaOriginalTemp = $env:TEMP }
if (-not (Test-Path Variable:PaOriginalTmp)) { $PaOriginalTmp = $env:TMP }
$env:TEMP = $PaScratch
$env:TMP = $PaScratch
if ([System.Net.NetworkInformation.IPGlobalProperties]::GetIPGlobalProperties().GetActiveTcpListeners().Port -contains $PaPort) { throw 'The recovery port is occupied.' }
& $PaCtl start -D $PaPgData -l $PaPgLog -w -t 45
if ($LASTEXITCODE -ne 0) { throw 'Startup did not report ready. Check the dedicated log and pg_ctl status before retrying.' }
$PaListeners = @([System.Net.NetworkInformation.IPGlobalProperties]::GetIPGlobalProperties().GetActiveTcpListeners() | Where-Object Port -eq $PaPort)
if ($PaListeners.Count -ne 1 -or $PaListeners[0].Address.ToString() -ne '127.0.0.1') { throw 'Unexpected recovery listener. Stop only the dedicated cluster.' }
$env:PGSSLMODE = 'verify-full'
$env:PGSSLROOTCERT = $PaCert
$env:PGGSSENCMODE = 'disable'
Invoke-PARecoveryTool $PaPsql @('-X','-w','-h','127.0.0.1','-p',"$PaPort",'-U',$PaOwner,'-d','postgres','-v','ON_ERROR_STOP=1','-c',"SELECT current_database(), current_user, current_setting('server_version'), current_setting('data_directory'), current_setting('listen_addresses'), inet_server_port(), (SELECT ssl FROM pg_stat_ssl WHERE pid=pg_backend_pid());")
```

Verify PostgreSQL 17.12, the dedicated owner, PGDATA under the encrypted
Recovery directory, the expected loopback port, and TLS. Set the dedicated target names privately. Create these databases only on first
initialization or for a separately approved fresh rehearsal. Keep the
existing verified copies for recovery.

```powershell
$PaRecoveryDb = Read-Host 'New empty schema 011 recovery database name'
$PaRehearsalDb = Read-Host 'New empty schema 012 rehearsal database name'
if ($PaRecoveryDb -notmatch '^[a-z][a-z0-9_]*$' -or $PaRehearsalDb -notmatch '^[a-z][a-z0-9_]*$' -or $PaRecoveryDb -eq $PaRehearsalDb) { throw 'Choose two distinct dedicated database names.' }
Invoke-PARecoveryTool $PaCreatedb @('-w','-h','127.0.0.1','-p',"$PaPort",'-U',$PaOwner,'--maintenance-db','postgres','--template','template0',$PaRecoveryDb)
Invoke-PARecoveryTool $PaCreatedb @('-w','-h','127.0.0.1','-p',"$PaPort",'-U',$PaOwner,'--maintenance-db','postgres','--template','template0',$PaRehearsalDb)
```

For fresh setup, validate a synthetic write in a temporary table in the
local postgres database. Skip these checks for the already populated
recovery and rehearsal targets. The transaction rolls back. Then verify both restore
targets are still empty. The expected sum is 3 and each target must report
zero relations, routines and types in public.

```powershell
Invoke-PARecoveryTool $PaPsql @('-X','-w','-h','127.0.0.1','-p',"$PaPort",'-U',$PaOwner,'-d','postgres','-v','ON_ERROR_STOP=1','-c','BEGIN; CREATE TEMP TABLE pa_storage_probe (n integer); INSERT INTO pa_storage_probe VALUES (1),(2); SELECT sum(n) AS synthetic_sum FROM pa_storage_probe; ROLLBACK;')
$PaEmptySql = "SELECT current_database(), (SELECT count(*) FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace WHERE n.nspname='public') AS relations, (SELECT count(*) FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace WHERE n.nspname='public') AS routines, (SELECT count(*) FROM pg_type t JOIN pg_namespace n ON n.oid=t.typnamespace WHERE n.nspname='public') AS types;"
Invoke-PARecoveryTool $PaPsql @('-X','-w','-h','127.0.0.1','-p',"$PaPort",'-U',$PaOwner,'-d',$PaRecoveryDb,'-v','ON_ERROR_STOP=1','-c',$PaEmptySql)
Invoke-PARecoveryTool $PaPsql @('-X','-w','-h','127.0.0.1','-p',"$PaPort",'-U',$PaOwner,'-d',$PaRehearsalDb,'-v','ON_ERROR_STOP=1','-c',$PaEmptySql)
```

Check the results before closing. Confirm data and pg_wal are inside the encrypted volume and
that pg_tblspc contains no links to other volumes. Stop before lock or
detach. If shutdown fails, leave the volume mounted and inspect the
dedicated log. The status command returns 3 for a stopped server. Keep
the previous synthetic lab and other Windows services untouched.

```powershell
Get-Item -LiteralPath $PaPgData,(Join-Path $PaPgData 'pg_wal') | Select-Object FullName,Attributes
Get-ChildItem -LiteralPath (Join-Path $PaPgData 'pg_tblspc') -Force
& $PaCtl stop -D $PaPgData -m fast -w -t 45
if ($LASTEXITCODE -ne 0) { throw 'The dedicated cluster did not stop. Do not lock or detach.' }
& $PaCtl status -D $PaPgData
if ($LASTEXITCODE -ne 3) { throw 'The dedicated cluster must report stopped.' }
if ([System.Net.NetworkInformation.IPGlobalProperties]::GetIPGlobalProperties().GetActiveTcpListeners().Port -contains $PaPort) { throw 'Investigate the remaining listener before locking.' }
Remove-Item Env:PGSSLMODE,Env:PGSSLROOTCERT,Env:PGGSSENCMODE -ErrorAction SilentlyContinue
$env:TEMP = $PaOriginalTemp
$env:TMP = $PaOriginalTmp
Set-Location -LiteralPath (Join-Path $env:SystemDrive '\')
```

Return to the administrator session for section 5's lock and detach
commands. Close all applications with files open on the encrypted volume.

The setup test used separate synthetic source and restore databases. The
maintained `db.backup` CLI restored schema 011 with matching counts and
fingerprints across all 22 application tables. The archive and verification records are stored privately on the encrypted
volume. After the synthetic setup test, the production archive was restored
into the two dedicated targets and migration 012 was rehearsed on its copy.

## 8. Retention and residual risks

After separate production approval, save timestamped native archives under
`Backups` and related evidence under `Manifests` on the encrypted volume.
Keep recovery data and scratch under `Recovery` and database logs under
`Logs`. Check free space on the encrypted volume and its host drive before
each backup or restore. Keep the archive, manifest and the restore record according to
the operator's approved retention policy. Verify the checksum before use.

Keep an independent, encrypted off-device copy of each retained backup and
its manifest. A second copy on the same host drive does not protect against
drive loss. Store recovery material separately from both media and verify
that it can be retrieved from another device. If copying the VHDX itself,
stop PostgreSQL, lock and detach the image first, and keep verified copies
on approved encrypted media. Follow approved disposal procedures for
expired copies. [Application backup and restore scope](backups.md)

The VHDX protects stored contents when locked. The Windows system and
host drives used during the rollout were unencrypted. While the data volume is unlocked, administrators, malware or agents in
the operator session can read data. Credentials or data may also reach the
host page file, hibernation image, crash dumps, endpoint telemetry, or
application and browser caches. Keep PostgreSQL and clients in dedicated
sessions, keep TEMP and TMP on the encrypted volume for recovery work, avoid copying personal
data to the host clipboard or logs, and close and detach promptly. If the
threat model requires protection of those host-level artifacts, use an
approved fully encrypted host for personal recovery. This procedure changes
no host encryption or security policies.
