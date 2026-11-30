-- Microsoft 365 accounts: the permissions each sign-in granted (so a token refresh asks for exactly those),
-- the person's Microsoft user id (to tell their own Teams messages apart), and Teams sync state.
alter table public.inbox_accounts
  add column if not exists scopes text,
  add column if not exists ms_user text,
  add column if not exists teams_sync timestamptz,
  add column if not exists teams_error text;
