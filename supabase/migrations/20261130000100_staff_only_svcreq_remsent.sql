-- Service requests from equipment QR labels (svcreq/<id>) and the reminders log (remsent/<id>) hold client
-- names, emails and phone numbers: office staff only, like the inbox.
create or replace function private.is_money_path(p text)
returns boolean language sql immutable set search_path = ''
as $$
  select p ~ '^(jamsos/|client/)?meta/(invoices|contracts|inbox)$'
      or p ~ '^(jamsos/|client/)?netline/v1/projects/[^/]+/invoices/'
      or p ~ '^stripe(pay|pm)/'
      or p ~ '^inboxmsg/'
      or p ~ '^(svcreq|remsent)/';
$$;
