# Deploy Phase 2B with migration 012 on Windows

## Completed rollout

Phase 2B was deployed from main commit `37d79cfc7bc73b60e271c473749ae7cd4514817f`
after [PR #1](https://github.com/BaseMar/ProgressAnalyzer/pull/1) merged.
Its source tree matches approved commit `9b5c7846a299ee7353835665a0208113e5a68032`.
Python 3.11 and 3.12 each passed 918 tests. Docker Compose acceptance passed.
[Main CI](https://github.com/BaseMar/ProgressAnalyzer/actions/runs/46321594925)

The native production archive, isolated restores, and migration rehearsal
passed verification. Production migration 012 completed with no pending or
unknown revisions. The link and provenance coverage, existing data, sequence
states, RLS, and hosted privileges passed verification. The production service
smoke passed in explicit read-only transactions. Hosted Personal authentication
and functionality, hosted Demo, and browser-session isolation passed.
The storage launcher repairs and live acceptance also passed.
[Recovery storage workflow](secure-backup-storage-windows.md#routine-use)

The operator authorized normal Personal usage with a one-time exception for
the original idle backend that remained unattributed. The original verifier
recorded `verification_completed: false`. This was a release signoff with
accepted uncertainty. The verifier rules and private evidence were preserved.
See [connection attribution](#connection-attribution-and-release-exceptions).

## Operator procedure

Use Windows PowerShell 5.1 or PowerShell 7 in a dedicated operator session. Run the
commands one at a time in order. Code blocks that define functions can be pasted
as a unit. Stop after any unexpected result or native command with a nonzero exit
code. Allow one maintenance window for the write pause, backup, isolated rehearsal,
migration, release and smoke tests. Use the rehearsal timings to assess whether
enough time remains to finish or recover.

The steps below describe the original 011-to-012 procedure for a separate
approved upgrade or rehearsal. Start with the release and local tool checks.
A production connection requires separate operator approval. The deployed
database already completed 012. Do not run its upgrade steps again.
Phase 2A is `d18f406ecada8019cec1fe90ccdd3f68e91baf5a`.

| Application and schema | Operational result |
| --- | --- |
| Phase 2B on 011 | Reads can work, but new links lack provenance and unlinking is blocked. Apply 012 before launching Phase 2B against Personal. |
| Phase 2A on 012 | Old writes can bypass provenance and the old migration CLI rejects 012. Keep old writers disconnected throughout the cutover. |
| Phase 2B on 012 | Personal uses the upgraded database. Demo creates its own synthetic SQLite database. |

Streamlit startup does not migrate Personal data. Confirm the repository, branch
and entry point in Community Cloud. If it tracks `main`, merging the PR is the
release trigger. Keep the PR unmerged until migration and verification are complete.
[Community Cloud update behavior](https://docs.streamlit.io/deploy/streamlit-community-cloud/manage-your-app#update-your-app)

## 1. Prepare a private Windows workspace

Open a dedicated non-elevated PowerShell without screen sharing. Keep managed
auditing in place and use the masked password prompts. Start in the repository
root. Before scheduling a production backup, use the
[Windows encrypted storage procedure](secure-backup-storage-windows.md)
to verify the VHDX identity, manual unlock, BitLocker protection, and restricted
NTFS permissions. Use the verified encrypted volume's `Backups` directory for
native archives, `Manifests` for evidence, `Recovery` for the isolated server
and scratch files, and `Logs` for recovery logs. Check free space on both the
encrypted volume and its host drive. Use a new run directory. Keep paths and
project identifiers in the private operator record outside Git and sync folders.

```powershell
$ErrorActionPreference = 'Stop'
$PaRepo = (git rev-parse --show-toplevel)
git status --short --branch
git rev-parse HEAD
$PaPython = (Resolve-Path -LiteralPath '.\.venv\Scripts\python.exe').Path
& $PaPython --version
& $PaPython -m pip check
$PaVolumeLetter = (Read-Host 'Verified unlocked encrypted volume letter, without a colon').Trim().ToUpperInvariant()
if ($PaVolumeLetter -notmatch '^[A-Z]$') { throw 'Expected a verified volume letter.' }
$PaVolumeRoot = [IO.Path]::GetPathRoot("${PaVolumeLetter}:\")
$PaPrivateRoot = (Resolve-Path -LiteralPath (Join-Path $PaVolumeRoot 'Backups')).Path
Get-Acl -LiteralPath $PaPrivateRoot | Format-List Owner,AccessToString
$PaRunName = 'migration-012-' + (Get-Date).ToUniversalTime().ToString('yyyyMMddTHHmmssZ')
$PaRun = Join-Path $PaPrivateRoot $PaRunName
$PaManifestRun = Join-Path (Join-Path $PaVolumeRoot 'Manifests') $PaRunName
if ((Test-Path -LiteralPath $PaRun) -or (Test-Path -LiteralPath $PaManifestRun)) { throw 'Choose a new ProgressAnalyzer run directory.' }
New-Item -ItemType Directory -Path $PaRun | Out-Null
New-Item -ItemType Directory -Path $PaManifestRun | Out-Null
$PaRunTemp = Join-Path (Join-Path $PaVolumeRoot 'Recovery\Temp') $PaRunName
New-Item -ItemType Directory -Path $PaRunTemp | Out-Null
$PaOriginalTemp = $env:TEMP
$PaOriginalTmp = $env:TMP
$env:TEMP = $PaRunTemp
$env:TMP = $PaRunTemp
$PaApp = Join-Path $PaRun 'phase2b'
$PaOldApp = Join-Path $PaRun 'phase2a'
git worktree add --detach $PaApp 9b5c7846a299ee7353835665a0208113e5a68032
git worktree add --detach $PaOldApp d18f406ecada8019cec1fe90ccdd3f68e91baf5a
git -C $PaApp rev-parse HEAD
git -C $PaOldApp rev-parse HEAD
Set-Location -LiteralPath $PaApp
```

Both worktree commands must succeed. They check out committed code separately
from local edits. Verify both hashes and use the existing checked venv by its
absolute path. Check that the dedicated shell has no inherited database settings.
If the following command lists anything, use a clean session or clear those process
settings before proceeding. It displays variable names only.

```powershell
Get-ChildItem Env: | Where-Object { $_.Name -match '^(PG|DATABASE_URL$|PERSONAL_PASSWORD_HASH$|PA_)' } | Select-Object -ExpandProperty Name
```

Define the following helpers once. They use process environment variables so
credentials are absent from command arguments, command history and saved files.
Enter passwords at a masked prompt. Avoid printing the process environment.
Clear the credentials after use and close the session. Production inspection
uses native `psql` for catalog checks. Migration previews and service probes
use the same psycopg2 driver as the application.

### Explicit read-only transactions

The tested Supabase Session pooler route left `transaction_read_only` off
despite receiving `default_transaction_read_only=on` as a startup option.
Start each sensitive read in an explicit read-only transaction and check
`transaction_read_only` on that same transaction before the workload.
Abort if the check fails. A check from a different connection, or a check of
the default setting, cannot establish the mode of the workload's transaction.
Keep TLS `verify-full` and the approved endpoint checks in place.
[SQLAlchemy read-only transactions](https://docs.sqlalchemy.org/en/20/dialects/postgresql.html#setting-read-only-deferrable)

```powershell
function Read-PASecret([string]$Prompt) {
    [System.Net.NetworkCredential]::new('', (Read-Host -Prompt $Prompt -AsSecureString)).Password
}

function Assert-PAExit([string]$Operation) {
    if ($LASTEXITCODE -ne 0) { throw "$Operation failed (exit $LASTEXITCODE). Stop and investigate." }
}

$PaReadCode = @(
    'import os, sys'
    'from sqlalchemy import create_engine'
    'from sqlalchemy.engine import make_url'
    'try:'
    '    url = make_url(os.environ[sys.argv[1]])'
    '    if url.drivername != "postgresql+psycopg2" or not url.host or not url.database or url.query.get("sslmode") != "verify-full":'
    '        raise ValueError("An explicit verified PostgreSQL route is required")'
    '    engine = create_engine(url, execution_options={"postgresql_readonly": True})'
    '    with engine.begin() as connection:'
    '        if connection.exec_driver_sql("SHOW transaction_read_only").scalar_one() != "on":'
    '            raise RuntimeError("Expected an explicit read-only transaction")'
    '        if not connection.connection.driver_connection.info.ssl_in_use:'
    '            raise RuntimeError("Expected TLS")'
    '        connection.exec_driver_sql("SET LOCAL TIME ZONE ''UTC''")'
    '        connection.exec_driver_sql("SET LOCAL DateStyle TO ''ISO, YMD''")'
    '        if os.environ["PA_SQL_MODE"] == "migration-preview":'
    '            from db.migrate import pending_migrations'
    '            pending = pending_migrations(connection)'
    '            print("Pending: " + (", ".join(item.REVISION for item in pending) or "none"))'
    '        else:'
    '            if os.environ["PA_SQL_MODE"] == "identity":'
    '                print(url.host, url.port or 5432, sep="|")'
    '            for row in connection.exec_driver_sql(os.environ["PA_SQL_TEXT"]):'
    '                print(*row, sep="|")'
    '    engine.dispose()'
    'except Exception as error:'
    '    raise SystemExit(f"Read-only check failed ({type(error).__name__})") from None'
) -join [Environment]::NewLine

function Invoke-PARead([string]$Target, [string]$Sql, [switch]$Identity) {
    if ($Target -eq 'PA_SOURCE_DATABASE_URL') {
        if (-not $env:PGPASSWORD -or $env:PGHOST -cne $PaSourceHost -or $env:PGPORT -ne '5432' -or $env:PGDATABASE -cne $PaSourceDb -or $env:PGUSER -cne $PaSourceUser -or $env:PGSSLMODE -ne 'verify-full' -or $env:PGSSLROOTCERT -cne $PaSourceCa) { throw 'Explicit verified production settings are required.' }
        $PaGuardSql = "SELECT 1 / (current_setting('transaction_read_only') = 'on')::int;"
        $PaCommands = @(
            '--command', 'BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY;'
            '--command', $PaGuardSql
            '--command', "SET LOCAL statement_timeout = '20s'; SET LOCAL TIME ZONE 'UTC'; SET LOCAL DateStyle TO 'ISO, YMD';"
            '--command', $Sql
            '--command', 'ROLLBACK;'
        )
        $PaRows = @(& $PaPsql -X -w -qAt --set ON_ERROR_STOP=1 @PaCommands)
        Assert-PAExit 'Production read-only SQL'
        if ($PaRows.Count -eq 0 -or $PaRows[0] -cne '1') { throw 'The transaction read-only guard did not pass.' }
        $PaRows | Select-Object -Skip 1
        return
    }
    $env:PA_SQL_TEXT = $Sql
    $env:PA_SQL_MODE = if ($Identity) { 'identity' } else { 'query' }
    try {
        $PaReadCode | & $PaPython - $Target
        Assert-PAExit 'Read-only SQL'
    }
    finally {
        Remove-Item Env:PA_SQL_TEXT,Env:PA_SQL_MODE -ErrorAction SilentlyContinue
    }
}

function Invoke-PAMigration([string]$Target, [switch]$Apply) {
    $PaMigrationUrl = [Environment]::GetEnvironmentVariable($Target, 'Process')
    if ([string]::IsNullOrWhiteSpace($PaMigrationUrl)) { throw 'Missing explicit migration URL.' }
    try {
        if ($Apply) {
            $env:DATABASE_URL = $PaMigrationUrl
            & $PaPython -m db.migrate --apply
            Assert-PAExit 'Migration CLI'
        } else {
            $env:PA_SQL_MODE = 'migration-preview'
            $PaReadCode | & $PaPython - $Target
            Assert-PAExit 'Explicit read-only migration preview'
        }
    }
    finally {
        Remove-Item Env:DATABASE_URL,Env:PA_SQL_MODE -ErrorAction SilentlyContinue
    }
}
```

## 2. Verify production identity, then select tools

**First production access gate.** Run this section only after the operator
approves the read-only production connection. Independently open
**ProgressAnalyzer** in the expected Supabase organization. Take the project
reference from **Project Settings** and copy the host and username from that
same project's **Connect → Session pooler** panel. The shared pooler username
ends in a dot followed by the project reference. The shared pooler hostname and
database name alone do not identify the project. Use the Session pooler's
documented port 5432. Capture the actual server version, schema revision and
aggregate link count privately for each approved run.
[Supabase connection modes and TLS](https://supabase.com/docs/guides/database/connecting-to-postgres)

Use the EDB **17.12-2 Windows x64 binary archive** and verify its SHA-256
before extraction. The package contains PostgreSQL **17.12**. Use the same
major for both backup and restore. The custom logical archive can be restored
across server architectures. Keep the binaries separate from the existing
Windows PostgreSQL installation and other projects' recovery assets.
These versions identify the verified rehearsal. Check supported, patched
tools against the actual source server for a later operation.
[EDB binary downloads](https://www.enterprisedb.com/download-postgresql-binaries) ·
[EDB package checksum](https://get.enterprisedb.com/postgresql/postgresql-17.12-2-windows-x64-binaries.zip.sha256) ·
[PostgreSQL backup compatibility](https://www.postgresql.org/docs/17/app-pgdump.html)

```powershell
$PaPgBin = Join-Path $env:LOCALAPPDATA 'ProgressAnalyzer\PostgreSQL\17.12-2\expanded\pgsql\bin'
$PaPsql = Join-Path $PaPgBin 'psql.exe'
$PaAuditSql = Join-Path $PaRepo 'docs\migration-012-readonly.sql'
& $PaPsql --version
& (Join-Path $PaPgBin 'pg_dump.exe') --version
& (Join-Path $PaPgBin 'pg_restore.exe') --version
$PaProjectRef = Read-Host 'ProgressAnalyzer reference from Project Settings'
$PaSourceHost = Read-Host 'Host from the same project Session pooler panel'
$PaSourceUser = Read-Host 'Migration user from the same panel, including the project suffix'
$PaSourceDb = Read-Host 'Database from the same panel'
if ($PaProjectRef -notmatch '^[a-z0-9]{20}$' -or $PaSourceHost -notmatch '^[a-z0-9-]+\.pooler\.supabase\.com$' -or -not $PaSourceUser.EndsWith(".$PaProjectRef",[StringComparison]::Ordinal) -or $PaSourceDb -ne 'postgres') { throw 'The Session pooler fields do not match the expected dashboard project.' }
$PaSourceCa = (Resolve-Path -LiteralPath (Read-Host 'Path to the dashboard Supabase CA in an ASCII-only local directory')).Path
if ($PaSourceCa -match '[^\x00-\x7F]') { throw 'Use a copy of the same Dashboard CA at an ASCII-only path outside Git.' }
```

Compare the host against that Dashboard panel before connecting. Copy the
certificate to the ASCII-only path if needed and compare the SHA-256 of both
copies. Keep `verify-full` enabled. Connection errors stay on the operator's
screen. Share only their category, not the full message or endpoint.
[PostgreSQL hostname and certificate verification](https://www.postgresql.org/docs/17/libpq-ssl.html)

```powershell
function Enable-PASourceSettings {
    if ($env:PGHOSTADDR -or $env:PGSERVICE -or $env:PGOPTIONS -or $env:PGPASSWORD) { throw 'Start with a clean operator shell for the production connection.' }
    $env:PGHOST = $PaSourceHost
    $env:PGPORT = '5432'
    $env:PGDATABASE = $PaSourceDb
    $env:PGUSER = $PaSourceUser
    $env:PGSSLMODE = 'verify-full'
    $env:PGSSLROOTCERT = $PaSourceCa
    $env:PGGSSENCMODE = 'disable'
    $env:PGCONNECT_TIMEOUT = '15'
}

function Disable-PASourceSettings {
    Remove-Item Env:PGHOST,Env:PGPORT,Env:PGDATABASE,Env:PGUSER,Env:PGSSLMODE,Env:PGSSLROOTCERT,Env:PGGSSENCMODE,Env:PGCONNECT_TIMEOUT,Env:PGPASSWORD,Env:PA_SOURCE_DATABASE_URL -ErrorAction SilentlyContinue
}

function Read-PASourceCredentials {
    Enable-PASourceSettings
    $env:PGPASSWORD = Read-PASecret 'Verified ProgressAnalyzer migration password'
    $env:PA_SOURCE_DATABASE_URL = 'postgresql+psycopg2://{0}:{1}@{2}:5432/{3}?sslmode=verify-full&sslrootcert={4}&connect_timeout=15' -f [Uri]::EscapeDataString($PaSourceUser),[Uri]::EscapeDataString($env:PGPASSWORD),$PaSourceHost,[Uri]::EscapeDataString($PaSourceDb),[Uri]::EscapeDataString($PaSourceCa)
}
```

```powershell
Enable-PASourceSettings
try { & $PaPsql -X -W --set ON_ERROR_STOP=1 --file $PaAuditSql; Assert-PAExit 'Read-only production audit' } finally { Disable-PASourceSettings }
$PaIdentitySql = "SELECT current_database(), current_schema(), current_user, current_setting('server_version'), (SELECT ssl FROM pg_stat_ssl WHERE pid = pg_backend_pid());"
$PaLedgerSql = 'SELECT revision FROM public.schema_migrations ORDER BY revision;'
```

The [audit SQL](migration-012-readonly.sql) checks the transaction mode and
finishes with `ROLLBACK`. For a pre-012 upgrade, confirm schema `public`, role
`postgres`, PostgreSQL major 17, 22 expected application
tables, and effective owner rights on all app tables and their sequences.
Confirm `CREATE` and `USAGE` on `public`, unfiltered SELECT on backfill sources,
ledger INSERT, and REFERENCES on `workout_sessions.session_id`. `BYPASSRLS`
alone gives no DDL ownership rights. Expect app RLS enabled, zero effective
Data API table and sequence grants, and zero direct PUBLIC grants. Confirm
`sole_pending_012` is true, unknown revisions are empty, and the provenance
table is absent. Record the aggregate linked-session count. A backend TLS flag
describes the pooler-to-server leg. The verified client TLS is established by
`verify-full` using the Dashboard CA and hostname.
After 012, rerun the audit in an explicit read-only transaction. Expect 23
application tables, an empty pending and unknown revision list, and equal
link and provenance counts with zero missing or extra snapshots.

For a failed connection, classify the error locally. A DNS error points to the
copied pooler host. A timeout points to reachability or endpoint mode. A root
certificate file error calls for checking the path and using an ASCII-only copy.
A certificate trust or hostname error calls for verifying the Dashboard CA and
host again. An authentication error calls for re-entering the raw database
password and checking the project suffix, including if the pooler reports an
unknown tenant or role. Keep TLS verification enabled.

Synthetic Windows tests reproduced a difference between the clients. The
bundled psycopg2/libpq 16.9 could not open a valid CA at a path containing a
non-ASCII character. Native `psql` 17.12 and 18.3 accepted that path.
An ASCII-only path containing spaces worked with all clients. Use that
form for the CA passed through the backup, restore and migration commands.

## 3. Pause and drain writers

Record the hosted source coordinates and last working release. Keep the original
runtime URL and Personal verifier in the vault. In Community Cloud **Settings →
Secrets**, remove the active `PERSONAL_PASSWORD_HASH` and set the following
placeholder, then reboot. Verify other environment settings cannot override
either key. Stop local Personal instances, scheduled jobs and other writers.
From a fresh browser session confirm Personal is unavailable and Demo still opens.

```toml
DATABASE_URL = "postgresql+psycopg2://maintenance:maintenance@127.0.0.1:1/maintenance"
```

If the app uses a distinct login, use the approved provider controls to fence
it and drain its old sessions. Keep the owner and recovery login available.
With a shared login, confirm every old writer has shut down or been disconnected.
Stop on unidentified or undrained writer sessions. The migration lock serializes
migration runners and does not block ordinary application writes.

```powershell
$PaWritersSql = "SELECT usename, application_name, state, xact_start IS NOT NULL AS open_transaction, count(*) FROM pg_stat_activity WHERE datname = current_database() AND backend_type = 'client backend' AND pid <> pg_backend_pid() GROUP BY 1,2,3,4 ORDER BY 1,2,3,4;"
Read-PASourceCredentials
Invoke-PARead 'PA_SOURCE_DATABASE_URL' $PaWritersSql
```

Keep the write pause through the post-release checks. If it cannot be enforced,
stop the deployment. Keep this inventory private and use the
[connection attribution rules](#connection-attribution-and-release-exceptions)
for ambiguous rows.

## 4. Back up production and verify the archive

Use the verified owner URL and explicit patched tool path. The native archive
contains Personal data from the application `public` schema. Save provider
recovery information, runtime roles, ownership and grants separately through
the approved process. The archive excludes those roles and grants and
provider-managed schemas. [Backup and restore scope](backups.md#postgresql)

The native `pg_dump` archive uses its own explicit read-only snapshot.
Keep the separate operator identity, mode and writer checks before invoking it.
[PostgreSQL 17 dump transaction](https://github.com/postgres/postgres/blob/REL_17_STABLE/src/bin/pg_dump/pg_dump.c)

```powershell
$PaStamp = (Get-Date).ToUniversalTime().ToString('yyyyMMddTHHmmssfffZ')
$PaDump = Join-Path $PaRun "progressanalyzer-pre012-$PaStamp.dump"
if (Test-Path -LiteralPath $PaDump) { throw 'Choose a new backup filename.' }
$PaArchiveName = [IO.Path]::GetFileName($PaDump)
$PaBackupMeta = Join-Path $PaManifestRun "$PaArchiveName.source.txt"
$PaSourceIdentity = @(Invoke-PARead 'PA_SOURCE_DATABASE_URL' $PaIdentitySql)
$PaSourceRevisions = @(Invoke-PARead 'PA_SOURCE_DATABASE_URL' $PaLedgerSql)
$PaLinkCount = @(Invoke-PARead 'PA_SOURCE_DATABASE_URL' "SELECT 'linked sessions after writer pause', count(*) FROM public.training_plan_session_links;")
$PaSourceRecord = @("ProgressAnalyzer, verified dashboard project, Session pooler, captured UTC $PaStamp") + $PaSourceIdentity + $PaSourceRevisions + $PaLinkCount
$PaSourceRecord | Set-Content -LiteralPath $PaBackupMeta -Encoding UTF8
& $PaPython -m db.backup create --url-env PA_SOURCE_DATABASE_URL --file $PaDump --pg-bin $PaPgBin
Assert-PAExit 'Backup'
$PaToc = Join-Path $PaManifestRun "$PaArchiveName.toc"
& (Join-Path $PaPgBin 'pg_restore.exe') --list --file $PaToc $PaDump
Assert-PAExit 'Archive inventory'
Select-String -LiteralPath $PaToc -Pattern 'TABLE DATA public (schema_migrations|training_plan_session_links|workout_sets) '
& (Join-Path $PaPgBin 'pg_restore.exe') --exit-on-error --file NUL $PaDump
Assert-PAExit 'Archive payload read-through'
$PaManifest = Join-Path $PaManifestRun "$PaArchiveName.sha256"
$PaArchiveHash = (Get-FileHash -LiteralPath $PaDump -Algorithm SHA256).Hash
"$PaArchiveHash  $PaArchiveName" | Set-Content -LiteralPath $PaManifest -Encoding Ascii
function Assert-PAArchive {
    $PaComputed = (Get-FileHash -LiteralPath $PaDump -Algorithm SHA256).Hash
    if ("$PaComputed  $PaArchiveName" -ne (Get-Content -LiteralPath $PaManifest -Raw).Trim()) { throw 'Archive checksum mismatch.' }
}
Assert-PAArchive
```

Expect all three data entries in the inventory, including entries for empty
tables. Keep the SHA-256 manifest with the protected release record and verify
it again before each restore. Confirm the archive by actually restoring it.

Record counts and fingerprints for the application tables while writers are
paused. These checks return aggregate integrity evidence, not individual workout
rows. The values belong in the private release record. Verify there are no
unexpected missing tables. The ledger and new table are checked separately.

```powershell
$PaTables = & $PaPython -c 'from db.access_security import APPLICATION_TABLES; print(*sorted(APPLICATION_TABLES), sep=chr(10))'
Assert-PAExit 'Read application table list'
$PaDataTables = @($PaTables | Where-Object { $_ -notin 'schema_migrations','workout_session_provenance' })
function Get-PAFingerprints([string]$Target) {
    foreach ($PaTable in $PaDataTables) {
        Invoke-PARead $Target "SELECT '$PaTable', count(*), md5(coalesce(string_agg(md5(to_jsonb(t)::text), '' ORDER BY md5(to_jsonb(t)::text) COLLATE `"C`"), '')) FROM public.$PaTable AS t;"
    }
}
$PaSourceFingerprints = @(Get-PAFingerprints 'PA_SOURCE_DATABASE_URL')
$PaSourceFingerprints | Set-Content -LiteralPath (Join-Path $PaManifestRun 'pre012-integrity.txt') -Encoding Ascii
$PaApiRolesSql = "SELECT rolname FROM pg_roles WHERE rolname IN ('anon','authenticated','service_role') ORDER BY rolname;"
$PaExpectedApiRoles = @(Invoke-PARead 'PA_SOURCE_DATABASE_URL' $PaApiRolesSql)
Disable-PASourceSettings
```

## 5. Start the encrypted loopback recovery instance

Start only after separate approval to rehearse recovery. Use the
[encrypted storage and recovery procedure](secure-backup-storage-windows.md#routine-use).
The existing recovery databases contain the verified 011 recovery and migrated
012 rehearsal copies. Preserve both. For a new rehearsal, use distinct empty
targets and verify TLS, loopback binding, the data directory, and emptiness using the
[recovery queries](secure-backup-storage-windows.md#7-start-validate-and-stop-the-recovery-cluster).
Keep the dedicated cluster separate from other PostgreSQL installations.

With the encrypted cluster running, keep the production URL cleared and
set the two explicit loopback URLs. Use the current-user DPAPI credential
and the local recovery certificate on the encrypted volume. Run as the same ordinary Windows
operator who initialized the cluster. A Windows recovery
instance can have different collation behavior from the managed source.
Stop if the restore exposes a provider extension or collation dependency
you cannot reproduce.

```powershell
$PaPort = [int](Read-Host 'Verified loopback recovery port')
$PaPgData = (Resolve-Path -LiteralPath (Read-Host 'Verified encrypted recovery PGDATA')).Path
$PaOwner = Read-Host 'Dedicated local recovery role'
$PaCert = (Resolve-Path -LiteralPath (Read-Host 'Trusted certificate on the encrypted volume')).Path
$PaCredentialFile = (Resolve-Path -LiteralPath (Read-Host 'DPAPI credential file on the encrypted volume')).Path
$PaRehearsalDb = Read-Host 'Verified empty 012 rehearsal database'
$PaRollbackDb = Read-Host 'Verified empty 011 recovery database'
if ($PaRehearsalDb -notmatch '^[a-z][a-z0-9_]*$' -or $PaRollbackDb -notmatch '^[a-z][a-z0-9_]*$' -or $PaRehearsalDb -eq $PaRollbackDb) { throw 'Choose two distinct dedicated targets.' }
foreach ($PaPath in $PaPgData,$PaCert,$PaCredentialFile) {
    if (-not $PaPath.StartsWith($PaVolumeRoot, [StringComparison]::OrdinalIgnoreCase)) { throw 'Expected a path on the encrypted volume.' }
}
if ($env:PA_SOURCE_DATABASE_URL -or $env:PGHOSTADDR -or $env:PGSERVICE) { throw 'Clear source and inherited routing settings before using recovery.' }
$PaLocalCa = [Uri]::EscapeDataString($PaCert)
$PaRecoverySecret = ConvertTo-SecureString ((Get-Content -LiteralPath $PaCredentialFile -Raw).Trim())
try {
    $PaLocalPassword = [Uri]::EscapeDataString([Net.NetworkCredential]::new('', $PaRecoverySecret).Password)
    $PaLocalUser = [Uri]::EscapeDataString($PaOwner)
    $env:PA_REHEARSAL_DATABASE_URL = "postgresql+psycopg2://{0}:{1}@127.0.0.1:{2}/{3}?sslmode=verify-full&sslrootcert={4}" -f $PaLocalUser,$PaLocalPassword,$PaPort,$PaRehearsalDb,$PaLocalCa
    $env:PA_ROLLBACK_DATABASE_URL = "postgresql+psycopg2://{0}:{1}@127.0.0.1:{2}/{3}?sslmode=verify-full&sslrootcert={4}" -f $PaLocalUser,$PaLocalPassword,$PaPort,$PaRollbackDb,$PaLocalCa
} finally {
    Remove-Variable PaLocalPassword -ErrorAction SilentlyContinue
    $PaRecoverySecret.Dispose()
    Remove-Variable PaRecoverySecret
}
$PaLocalIdentitySql = "SELECT current_database(), current_schema(), current_user, host(inet_server_addr()), inet_server_port(), current_setting('data_directory'), current_setting('listen_addresses'), current_setting('server_version'), (SELECT ssl FROM pg_stat_ssl WHERE pid = pg_backend_pid());"
Invoke-PARead 'PA_REHEARSAL_DATABASE_URL' $PaLocalIdentitySql -Identity
Invoke-PARead 'PA_ROLLBACK_DATABASE_URL' $PaLocalIdentitySql -Identity
```

Verify both database names, the encrypted data directory, loopback address,
chosen port, server version and TLS. If production has the listed API roles,
create their test counterparts once in the dedicated cluster only. The role
names below come from the fixed allowlist queried in step 4. If the runtime
uses a separate login, reproduce its approved access with a separate local
test login and credential. Define `Invoke-PARecoveryTool` from the
[recovery procedure](secure-backup-storage-windows.md#7-start-validate-and-stop-the-recovery-cluster)
in this ordinary operator shell before running these commands.

```powershell
$env:PGSSLMODE = 'verify-full'
$env:PGSSLROOTCERT = $PaCert
$env:PGGSSENCMODE = 'disable'
foreach ($PaRole in $PaExpectedApiRoles) {
    Invoke-PARecoveryTool $PaPsql @('-X','-w','-h','127.0.0.1','-p',"$PaPort",'-U',$PaOwner,'-d','postgres','-v','ON_ERROR_STOP=1','-c',"CREATE ROLE $PaRole NOLOGIN")
}
```

## 6. Restore and rehearse migration 012

```powershell
Assert-PAArchive
& $PaPython -m db.backup restore --url-env PA_REHEARSAL_DATABASE_URL --file $PaDump --pg-bin $PaPgBin
Assert-PAExit 'Restore migration rehearsal'
Invoke-PARead 'PA_REHEARSAL_DATABASE_URL' $PaLedgerSql
$PaRestoredFingerprints = @(Get-PAFingerprints 'PA_REHEARSAL_DATABASE_URL')
if (Compare-Object -ReferenceObject $PaSourceFingerprints -DifferenceObject $PaRestoredFingerprints) { throw 'Restored data differs from the source snapshot.' }
Invoke-PAMigration 'PA_REHEARSAL_DATABASE_URL'
```

Expect `Pending: 012_session_provenance` and no additional pending changes.
Apply to the isolated copy, then repeat the integrity and ledger checks.

```powershell
Invoke-PAMigration 'PA_REHEARSAL_DATABASE_URL' -Apply
Invoke-PAMigration 'PA_REHEARSAL_DATABASE_URL'
$PaMigratedFingerprints = @(Get-PAFingerprints 'PA_REHEARSAL_DATABASE_URL')
if (Compare-Object -ReferenceObject $PaSourceFingerprints -DifferenceObject $PaMigratedFingerprints) { throw 'Migration changed pre-existing data.' }
```

Expect `Applied: 012_session_provenance` and then `Pending: none`. Use the same
verification function on the isolated rehearsal and later on production.
Run it before any writes to the migrated copy. The RLS summary must cover the full
application table list. Every existing API role must have zero effective table,
column and app-sequence access. Check the intended runtime role, including any
separate owner and runtime roles, with the same access assumptions as production.

```powershell
$PaCoverageSql = "SELECT count(l.session_id) AS links, count(p.session_id) AS snapshots, count(*) FILTER (WHERE p.session_id IS NULL) AS missing, count(*) FILTER (WHERE l.session_id IS NULL) AS unexpected FROM public.training_plan_session_links l FULL JOIN public.workout_session_provenance p USING (session_id);"
$PaSourceMatchSql = 'SELECT count(*) FROM public.workout_session_provenance p LEFT JOIN public.training_plan_session_links l USING (session_id) LEFT JOIN public.training_plan_days d ON d.day_id = l.day_id LEFT JOIN public.training_plan_versions v ON v.version_id = d.version_id LEFT JOIN public.training_plans t ON t.plan_id = v.plan_id WHERE (p.plan_id,p.plan_created_at,p.version_id,p.day_id,p.scheduled_date) IS DISTINCT FROM (t.plan_id,t.created_at,v.version_id,l.day_id,l.scheduled_date);'
$PaPhaseSql = 'SELECT phase, count(*) FROM public.workout_session_provenance GROUP BY phase ORDER BY phase;'
$PaProvSql = "SELECT c.relrowsecurity, pg_get_userbyid(c.relowner), pg_get_serial_sequence('public.workout_session_provenance', 'session_id') FROM pg_class c WHERE c.oid = 'public.workout_session_provenance'::regclass;"
$PaScopeSql = "WITH app AS (SELECT c.oid, c.relowner, c.relacl, c.relrowsecurity FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace WHERE n.nspname = 'public' AND c.relkind IN ('r','p') AND c.relname::text = ANY (string_to_array('$($PaTables -join ',')', ',')))"
$PaRlsSql = "$PaScopeSql SELECT count(*) AS app_tables, count(*) FILTER (WHERE relrowsecurity) AS with_rls, (SELECT count(*) FROM app a CROSS JOIN LATERAL aclexplode(coalesce(a.relacl,acldefault('r',a.relowner))) p WHERE p.grantee=0) AS public_table_grants FROM app;"
$PaApiSql = "$PaScopeSql, seq AS (SELECT DISTINCT d.objid AS oid FROM pg_depend d JOIN app a ON a.oid = d.refobjid JOIN pg_class c ON c.oid = d.objid WHERE d.classid = 'pg_class'::regclass AND d.refclassid = 'pg_class'::regclass AND d.deptype IN ('a','i') AND c.relkind = 'S') SELECT r.rolname, (SELECT count(*) FROM app a WHERE has_table_privilege(r.oid,a.oid,'SELECT,INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER') OR has_any_column_privilege(r.oid,a.oid,'SELECT,INSERT,UPDATE,REFERENCES')) AS accessible_tables, (SELECT count(*) FROM seq s WHERE has_sequence_privilege(r.oid,s.oid,'USAGE,SELECT,UPDATE')) AS accessible_sequences FROM pg_roles r WHERE r.rolname IN ('anon','authenticated','service_role') ORDER BY r.rolname;"
function Test-PAMigration012([string]$Target) {
    foreach ($PaSql in $PaLedgerSql,$PaCoverageSql,$PaSourceMatchSql,$PaPhaseSql,$PaProvSql,$PaRlsSql,$PaApiSql) {
        Invoke-PARead $Target $PaSql
    }
}
Test-PAMigration012 'PA_REHEARSAL_DATABASE_URL'
```

Compare snapshot count with the captured link count. Expect zero missing,
unexpected and source-mismatch rows. Unknown phase is valid for an assignment
whose phase could not be established. Compare the full snapshots against the
expected source prescription, exercise lineage and replacement matches.
Compare constraints, indexes and original sequence definitions and states
against the saved baseline. Expect the approved owner, enabled RLS, and no
new sequence for the provenance table. The aggregate RLS result must
show all 23 application tables covered and zero direct public table grants.
The API-role query prints only roles present in the target. Check the query
against the expected role inventory. Run the [read-only audit SQL](migration-012-readonly.sql)
for PUBLIC column and sequence grants and ownership as well. Verify provider
security findings and runtime access before restoring Personal.
[Database access checks](database-security.md#verify)

Run Phase 2B privately on the isolated migrated copy. Use the loopback-only
app address and the explicit rehearsal URL. Stop the app before proceeding.

```powershell
$env:DATABASE_URL = $env:PA_REHEARSAL_DATABASE_URL
try { & $PaPython -m streamlit run personal_app.py --server.address 127.0.0.1 --server.port 8512 } finally { Remove-Item Env:DATABASE_URL -ErrorAction SilentlyContinue }
```

Use a disposable test plan and sessions on the restored copy. Exercise import,
set corrections, link, replacement, unlink, relink, plan deletion, and
recommendations for return from a moved deload. Check preview and copied
targets. Verify set count, exercise identities, load and RIR values, and
classifications before and after unlinking. Record restore and migration
duration and leave enough time to recover.

## 7. Rehearse recovery on schema 011

Restore again into the second, still-empty database. Use the Phase 2A
worktree and its migration runner for this copy. This recreates the version pair
needed for rollback, independently of the rehearsed 012 copy.

```powershell
Assert-PAArchive
& $PaPython -m db.backup restore --url-env PA_ROLLBACK_DATABASE_URL --file $PaDump --pg-bin $PaPgBin
Assert-PAExit 'Restore Phase 2A recovery'
$PaRollbackFingerprints = @(Get-PAFingerprints 'PA_ROLLBACK_DATABASE_URL')
if (Compare-Object -ReferenceObject $PaSourceFingerprints -DifferenceObject $PaRollbackFingerprints) { throw 'Phase 2A recovery data differs from the source.' }
Invoke-PARead 'PA_ROLLBACK_DATABASE_URL' $PaLedgerSql
Set-Location -LiteralPath $PaOldApp
Invoke-PAMigration 'PA_ROLLBACK_DATABASE_URL'
Invoke-PAMigration 'PA_ROLLBACK_DATABASE_URL' -Apply
$env:DATABASE_URL = $env:PA_ROLLBACK_DATABASE_URL
try { & $PaPython -m streamlit run personal_app.py --server.address 127.0.0.1 --server.port 8513 } finally { Remove-Item Env:DATABASE_URL -ErrorAction SilentlyContinue }
Set-Location -LiteralPath $PaApp
```

Expect schema 011, `Pending: none`, and `Applied: none`. The apply run
re-establishes migration 010 access hardening on the recovered target. Verify
all four pages and the previous app's next-workout preview. Rehearse the
provider-specific owner and runtime grants needed for a full recovery.

After both rehearsals finish, stop only the dedicated cluster and clear its
connection variables. Retain the protected copies according to the operator's
approved retention policy.

```powershell
$PaStopTool = (Resolve-Path -LiteralPath (Read-Host 'Path to the verified dedicated recovery stop launcher')).Path
powershell.exe -NoProfile -ExecutionPolicy RemoteSigned -File $PaStopTool
Assert-PAExit 'Stop the dedicated ProgressAnalyzer cluster'
Remove-Item Env:PA_REHEARSAL_DATABASE_URL,Env:PA_ROLLBACK_DATABASE_URL -ErrorAction SilentlyContinue
Remove-Item Env:PGSSLMODE,Env:PGSSLROOTCERT,Env:PGGSSENCMODE -ErrorAction SilentlyContinue
```

## 8. Preview, approve and apply production migration 012

**Production migration gate.** Verify the restored-copy checks, protected
archive checksum, recovery timing and an enforced writer pause. Reconfirm
the exact approved application checkout and independently verified production
identity. If the backup is no longer current because a writer resumed, stop
and take a fresh verified backup and rerun the rehearsal.

```powershell
Set-Location -LiteralPath $PaApp
git rev-parse HEAD
Assert-PAArchive
Read-PASourceCredentials
Invoke-PARead 'PA_SOURCE_DATABASE_URL' $PaIdentitySql -Identity
Invoke-PARead 'PA_SOURCE_DATABASE_URL' $PaWritersSql
$PaProductionBefore = @(Get-PAFingerprints 'PA_SOURCE_DATABASE_URL')
if (Compare-Object -ReferenceObject $PaSourceFingerprints -DifferenceObject $PaProductionBefore) { throw 'Production no longer matches the backup baseline.' }
Invoke-PAMigration 'PA_SOURCE_DATABASE_URL'
```

Expect **only** `Pending: 012_session_provenance`. This preview invokes the
maintained pending-revision check over psycopg2 in a verified read-only
transaction. A successful `psql` session alone does not validate that driver
path. On any unexpected result, stop with Personal paused. Obtain explicit
operator approval, then recheck the verified source identity, drained writers,
archive baseline and sole pending revision immediately before applying.

```powershell
Invoke-PAMigration 'PA_SOURCE_DATABASE_URL' -Apply
Invoke-PAMigration 'PA_SOURCE_DATABASE_URL'
Test-PAMigration012 'PA_SOURCE_DATABASE_URL'
$PaProductionAfter = @(Get-PAFingerprints 'PA_SOURCE_DATABASE_URL')
if (Compare-Object -ReferenceObject $PaSourceFingerprints -DifferenceObject $PaProductionAfter) { throw 'Production records differ from the paused snapshot. Keep Personal fenced.' }
Disable-PASourceSettings
```

Expect `Applied: 012_session_provenance`, then `Pending: none`, matched
provenance coverage, RLS, privileges, and no changes to recorded data.
Stop with the write pause in place on a mismatch or migration error.
Use a fresh read-only connection to determine the outcome if the commit is
uncertain. Do not retry automatically.
Migration 012 and the final access hardening commit together.
An apply run can reapply access hardening when no revisions are pending.
Use repeat applies only in isolated rehearsals.

## 9. Release and smoke-test while Personal remains paused

Get separate operator approval for the application release. If Community Cloud
tracks `main`, merge only the approved PR after the database checks pass.
Verify that the deployed tree matches the approved implementation, then reboot
Cloud to clear old sessions and imported modules. Keep the hosted Personal fence
in place. [Community Cloud reboot](https://docs.streamlit.io/deploy/streamlit-community-cloud/manage-your-app/reboot-your-app)

Check the hosted Demo in a fresh unauthenticated session. Open Overview,
Analysis, Plan and History, and try the next-workout preview and copy action.
Edit a fictional Demo assignment and verify that a second session is isolated.
Relink the edit or reset the disposable Demo session.

For the production service smoke, run the approved code privately over the
verified runtime route. Bind the workload to the same connection and explicit
read-only transaction that passed the identity and mode checks. The example
checks both recommendation entry points without printing personal rows. Keep
browser and write smokes on the isolated copy until reopening is authorized.

```powershell
$env:PA_SMOKE_HOST = $PaSourceHost
$env:PA_SMOKE_DATABASE = $PaSourceDb
$env:PA_SMOKE_ROLE = Read-Host 'Expected server role for the verified runtime route'
$env:PA_SMOKE_URL = Read-PASecret 'Verified production runtime URL for private read-only smoke'
try {
    @'
import os
from datetime import date, timedelta

from sqlalchemy import create_engine
from sqlalchemy.engine import make_url

from data_manager import DataManager
from db.bootstrap import ConnectionScope
from db.migrate import pending_migrations

try:
    url = make_url(os.environ["PA_SMOKE_URL"])
    expected_db = os.environ["PA_SMOKE_DATABASE"]
    expected_role = os.environ["PA_SMOKE_ROLE"]
    if (url.drivername != "postgresql+psycopg2" or url.host != os.environ["PA_SMOKE_HOST"]
            or url.database != expected_db or url.port != 5432
            or url.query.get("sslmode") != "verify-full" or not url.query.get("sslrootcert")):
        raise RuntimeError("Unexpected runtime route")
    engine = create_engine(url, execution_options={"postgresql_readonly": True})
    try:
        with engine.connect() as connection:
            identity = tuple(connection.exec_driver_sql(
                "SELECT current_database(), current_schema(), current_user, "
                "current_setting('transaction_read_only'), pg_is_in_recovery()"
            ).one())
            if identity != (expected_db, "public", expected_role, "on", False):
                raise RuntimeError("Unexpected production identity or transaction mode")
            if not connection.connection.driver_connection.info.ssl_in_use or pending_migrations(connection):
                raise RuntimeError("TLS or migration state did not pass")
            manager = DataManager(engine=ConnectionScope(connection))
            plans = manager.load_training_plans()
            today = date.today()
            plan = plans[0]
            start = max(today, plan.draft.effective_from)
            end = start + timedelta(days=28)
            slots = manager.load_scheduled_workouts(plan.plan_id, start, end)
            slot = next(item for item in slots if item.session_id is None)
            context = manager.prepare_plan_context(plan.plan_id, start, end, as_of=today)
            prepared = context.prepare_workout(slot.day_id, slot.scheduled_date)
            result = manager.recommend_prepared_workout(prepared)
            direct = manager.load_workout_recommendations(
                plan.plan_id, slot.day_id, slot.scheduled_date, as_of=today
            )
            if not result.exercises or direct != result:
                raise RuntimeError("Recommendation results did not agree")
            print("Read-only plan and recommendation smoke passed")
    finally:
        engine.dispose()
except Exception as error:
    raise SystemExit(f"Read-only production smoke failed ({type(error).__name__})") from None
'@ | & $PaPython -
    Assert-PAExit 'Explicit read-only production smoke'
}
finally {
    Remove-Item Env:PA_SMOKE_HOST,Env:PA_SMOKE_DATABASE,Env:PA_SMOKE_ROLE,Env:PA_SMOKE_URL -ErrorAction SilentlyContinue
}
```

Check the expected plan and linked and retained context during the service
smoke using aggregate results. Keep the fence on any error.

## 10. Resume or roll back

Obtain separate operator approval before restoring the vaulted Cloud runtime
URL and Personal verifier. Restoring the runtime URL enables production write
capability. Reenable the approved runtime login if fenced, then reboot.
In fresh browser sessions check Personal authentication and Demo isolation.
Inspect Overview, Analysis, Plan, History, existing links and retained
context, recommendations, and the workout note preview without saving
changes. Compare data, revision, sequences, security, and the connection
inventory with the verified baseline in explicit read-only transactions.
Resume normal usage only after release signoff. If a material issue appears
during reopening, restore the maintenance configuration and reboot.

Retain the archive, manifest and recovery record as approved. Keep an independent encrypted
off-device copy with recovery material stored separately. Stop recovery
processes, restore process TEMP and TMP, and leave the encrypted volume in
each terminal. Follow the
[storage launcher workflow](secure-backup-storage-windows.md#routine-use)
and independently verify detachment. Use the
[manual fallback](secure-backup-storage-windows.md#5-test-lock-detach-attach-and-unlock)
when needed.

```powershell
Set-Location -LiteralPath $PaRepo
$env:TEMP = $PaOriginalTemp
$env:TMP = $PaOriginalTmp
```

- **Migration failed.** Keep the fence. Verify schema 011, access controls and
  absence of the new table with a fresh read-only connection. If confirmed,
  the operator can reopen Phase 2A or approve a new rehearsal and attempt.
- **Migration committed and writes are still paused.** There is no
  down-migration. Keep the fence and fix forward, or restore the checked
  pre-012 archive into a separate empty recovery target. Re-establish owner,
  runtime access and provider configuration. Validate Phase 2A against 011 as
  in step 7. If Cloud already loaded Phase 2B, land a reviewed revert before
  pointing the hosted app at the recovery target. Seek approval before reopening.
- **Writes resumed on 012.** Fence writes and secure a new 012 backup. Recovering
  from pre-012 data requires explicit approval and reconciliation of later
  writes. Preserve the migrated database for that work.

## Connection attribution and release exceptions

Supavisor counts client connections to the pooler separately from PostgreSQL
backends that the pooler opens. `pg_stat_activity` describes the database
backends. On the tested Session pooler route, the known diagnostic backend
remained visible after its client disconnected. An idle backend can therefore
outlast its originating client. Backend state and application name alone
cannot identify a live client.
[Supabase pooling and limits](https://supabase.com/docs/guides/database/connecting-to-postgres/pooling-and-limits)

Use a fresh client measurement from the Shared Pooler Client Connections
report when available. Its samples are delayed and aggregate. Correlate
Pooler Logs with the intended application and verifier activity. Record
diagnostic connections separately and keep raw metadata private. An absent
chart, a stale measurement, or a quiet log cannot establish client identity.
Treat these as separate from the live PostgreSQL backend inventory.
[Supabase reports](https://supabase.com/docs/guides/observability/reports) ·
[Supavisor Pooler Logs](https://supabase.com/docs/guides/database/supavisor#troubleshooting-supavisor-errors)

The chart was unavailable during the Phase 2B signoff. The operator's log
review found no unexplained successful authentication. The known disabled
Data API missing-schema log entries were separate from the attribution
decision. Leave the Data API and schemas alone when these entries recur.
The original backend stayed unattributed, with no active or open
transaction observed. The operator accepted that the available telemetry
could not conclusively rule out an unidentified privileged client or
read-only access. This exception applies only to this release. Retain the
original failed verifier and diagnostic evidence outside Git. An
unresolved connection gate on a future release requires a new decision.
[Known disabled Data API log entry](https://supabase.com/kb/troubleshooting/schema-pg_pgrst_no_exposed_schemas-does-not-exist)
