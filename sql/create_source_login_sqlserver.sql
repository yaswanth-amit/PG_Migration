-- Read-only SQL Server login for the TPM migration tool (the SOURCE side).
-- STATUS: DRAFT FOR REVIEW. Run by a DBA on a test server first, then through the normal change-control process.
--
-- What the tool does on the source: SELECT only (row counts, column lists, the data). It never writes.
-- So this login gets read access to one database and an explicit DENY on every kind of write.
--
-- No password is stored in this script. The login is created DISABLED with a random password nobody knows.
-- The DBA then sets the real password (SSMS: Login Properties, or the ALTER LOGIN line at the end) and enables it.
-- Never send the password by chat or e-mail, and do not save it in a file. Staff type it on the tool's connection screen.
--
-- Edit the database name below to the SOURCE database the migration reads, then run the script in SSMS or sqlcmd.

USE [master];
GO

IF SUSER_ID(N'tpm_migration_reader') IS NULL
BEGIN
    DECLARE @random nvarchar(128) = CONVERT(nvarchar(36), NEWID()) + CONVERT(nvarchar(36), NEWID());
    DECLARE @create nvarchar(max) =
        N'CREATE LOGIN [tpm_migration_reader] WITH PASSWORD = N''' + @random + N''', '
      + N'CHECK_POLICY = ON, CHECK_EXPIRATION = OFF, DEFAULT_DATABASE = [master]';
    EXEC (@create);
    ALTER LOGIN [tpm_migration_reader] DISABLE;          -- stays disabled until the DBA sets the password and enables it
END
GO

-- ---- EDIT: the source database ------------------------------------------------------------------------------
USE [TPM_01122026];
GO

IF USER_ID(N'tpm_migration_reader') IS NULL
    CREATE USER [tpm_migration_reader] FOR LOGIN [tpm_migration_reader];
GO

-- Read every table and view of this database.
ALTER ROLE [db_datareader] ADD MEMBER [tpm_migration_reader];

-- Belt and braces: the login can never change data or structure, even if somebody adds it to another role later.
ALTER ROLE [db_denydatawriter] ADD MEMBER [tpm_migration_reader];
DENY INSERT, UPDATE, DELETE, ALTER, CONTROL, EXECUTE, CREATE TABLE, CREATE VIEW, CREATE PROCEDURE TO [tpm_migration_reader];
GO

-- ---- Afterwards (DBA, once) -------------------------------------------------------------------------------------
--   ALTER LOGIN [tpm_migration_reader] WITH PASSWORD = N'<typed by the DBA>';   -- or use SSMS, which does not leave it in a file
--   ALTER LOGIN [tpm_migration_reader] ENABLE;
-- Then put the NAME (not the password) in the tool's .env:   SRC_DB_USER=tpm_migration_reader

-- ---- Check (should return the two roles and no write permission) ---------------------------------------------------
-- SELECT r.name AS role_name FROM sys.database_role_members m
--   JOIN sys.database_principals r ON r.principal_id = m.role_principal_id
--   JOIN sys.database_principals u ON u.principal_id = m.member_principal_id WHERE u.name = N'tpm_migration_reader';
-- EXECUTE AS USER = N'tpm_migration_reader';  SELECT TOP 1 * FROM sys.tables;  REVERT;

-- ---- Remove (when the migration is over) -----------------------------------------------------------------------------
-- DROP USER [tpm_migration_reader];                      -- in the source database
-- USE [master]; DROP LOGIN [tpm_migration_reader];
