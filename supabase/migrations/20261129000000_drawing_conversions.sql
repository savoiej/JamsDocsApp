-- Scan-to-CAD: drawing conversion jobs.
-- SITREP uploads a PDF to the private "assets" bucket and adds a row here (status 'queued').
-- The conversion worker (worker/ in this repo, a separate service) claims rows with
-- public.claim_conversion() using the service-role key, runs the converter, uploads its outputs to
-- the same "assets" bucket and writes the result back. People never update results directly.

create table public.conversions (
  id uuid primary key default gen_random_uuid(),
  created_at timestamptz not null default now(),
  created_by uuid references auth.users (id) on delete set null default auth.uid(),
  file_name text not null check (char_length(file_name) between 1 and 200),
  input_asset text not null check (input_asset ~ '^[A-Za-z0-9._-]{1,200}$'),
  page integer not null default 0 check (page between 0 and 9999),
  settings jsonb not null default '{}'::jsonb,
  project_ref text check (project_ref is null or char_length(project_ref) <= 200),
  status text not null default 'queued' check (status in ('queued', 'running', 'done', 'error', 'cancelled')),
  progress text,
  attempts integer not null default 0,
  worker text,
  started_at timestamptz,
  finished_at timestamptz,
  result jsonb,
  error text
);
comment on table public.conversions is 'Scan-to-CAD jobs: a drawing PDF in the assets bucket, the settings to convert it with, and the worker''s result (DXF, plan image, device tags).';
create index conversions_queue_idx on public.conversions (created_at) where status = 'queued';
create index conversions_created_by_idx on public.conversions (created_by);

alter table public.conversions enable row level security;

create policy "Team sees conversions"
  on public.conversions for select to authenticated
  using ((select private.is_member()));

create policy "Team queues conversions"
  on public.conversions for insert to authenticated
  with check ((select private.is_member()) and status = 'queued' and created_by = (select auth.uid())
              and result is null and started_at is null and finished_at is null and attempts = 0);

-- the only change people can make is cancelling a job that hasn't finished
create policy "Team cancels conversions"
  on public.conversions for update to authenticated
  using ((select private.is_member()) and status in ('queued', 'running'))
  with check ((select private.is_member()) and status = 'cancelled');

create policy "Team removes conversions"
  on public.conversions for delete to authenticated
  using ((select private.is_member()));

-- Supabase grants new public tables everything by default; drop that so the column limits below hold.
revoke all on public.conversions from anon, authenticated;
grant select, delete on public.conversions to authenticated;
grant insert (file_name, input_asset, page, settings, project_ref) on public.conversions to authenticated;
grant update (status) on public.conversions to authenticated;

-- live status in open windows
alter publication supabase_realtime add table public.conversions;

-- Worker: take the oldest queued job (or one whose worker died mid-run) and mark it running.
-- skip locked lets several workers run side by side without taking the same job.
create or replace function public.claim_conversion(worker_name text)
returns setof public.conversions
language plpgsql
security definer
set search_path = ''
as $$
begin
  return query
  update public.conversions c
     set status = 'running', started_at = now(), attempts = c.attempts + 1,
         worker = left(worker_name, 100), progress = 'Starting', error = null
   where c.id = (
     select q.id from public.conversions q
      where (q.status = 'queued')
         or (q.status = 'running' and q.started_at < now() - interval '30 minutes' and q.attempts < 3)
      order by q.created_at
      limit 1
      for update skip locked)
  returning c.*;
end;
$$;
revoke all on function public.claim_conversion(text) from public, anon, authenticated;
grant execute on function public.claim_conversion(text) to service_role;
