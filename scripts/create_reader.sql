\if :{?reader_user}
\else
  \error reader_user psql variable is required
\endif
\if :{?reader_password}
\else
  \error reader_password psql variable is required
\endif

SELECT format('CREATE ROLE %I LOGIN PASSWORD %L', :'reader_user', :'reader_password')
WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = :'reader_user')
\gexec

SELECT format('GRANT asset_data_reader TO %I', :'reader_user')
\gexec

