-- Provision a dedicated connection role. The login password is set separately.
create role pluto_app nologin noinherit nosuperuser nocreatedb nocreaterole nobypassrls;
grant authenticated to pluto_app;
