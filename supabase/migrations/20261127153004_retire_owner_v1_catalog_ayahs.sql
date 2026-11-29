-- Replace the active catalog while keeping the original sequence for audit and receipt replay.
-- Fail immediately if live activity competes for the tables needed at cutover.
-- Use a DO block so LOCK TABLE also works in the CLI's implicit transaction.
do $cutover_lock$
begin
  lock table public.calm_reels_v1_cycle_state in access exclusive mode nowait;
  lock table public.calm_reels_v1_catalog_members in access exclusive mode nowait;
  lock table public.calm_reels_v1_dispatch_claims,
    public.calm_reels_v1_reviewed_passages,
    public.calm_reels_v1_confirmed_posts in share row exclusive mode nowait;
  lock table public.calm_reels_v1_completed_cycles in access exclusive mode nowait;
end;
$cutover_lock$;

-- Renaming preserves the original table OID and foreign-key references held
-- by dispatch and approval rows. The replacement is the active catalog.
alter table public.calm_reels_v1_catalog_members rename to calm_reels_v1_catalog_history;

create table public.calm_reels_v1_catalog_members (
  ordinal integer constraint calm_reels_v1_active_ordinal_pk primary key
    check (ordinal between 1 and 2209),
  ayah_key text not null constraint calm_reels_v1_active_ayah_key_unique unique
    references public.calm_reels_v1_catalog_history(ayah_key)
);

insert into public.calm_reels_v1_catalog_members (ordinal,ayah_key)
select row_number() over (order by ordinal)::integer,ayah_key
from public.calm_reels_v1_catalog_history
where ayah_key not in ('2:70','2:73');

alter table public.calm_reels_v1_catalog_members enable row level security;
alter table public.calm_reels_v1_catalog_history enable row level security;
-- Hosted defaults can pregrant write rights. Preserve catalog reads only.
revoke all on table public.calm_reels_v1_catalog_members,
  public.calm_reels_v1_catalog_history from public,anon,authenticated,service_role;
revoke all (ordinal,ayah_key) on table public.calm_reels_v1_catalog_history
  from public,anon,authenticated,service_role;
grant select on public.calm_reels_v1_catalog_members,public.calm_reels_v1_catalog_history
  to service_role;

-- Detect any historical member within the range omitted from the active catalog.
create function public.calm_reels_v1_range_intersects_inactive_ayah(
  p_first_ayah_key text, p_last_ayah_key text
) returns boolean
language sql stable security invoker
set search_path = ''
as $range$
  select exists (
    select 1
    from public.calm_reels_v1_catalog_history historical
    join public.calm_reels_v1_catalog_history first_member
      on first_member.ayah_key=p_first_ayah_key
    join public.calm_reels_v1_catalog_history last_member
      on last_member.ayah_key=p_last_ayah_key
    where historical.ordinal
      between least(first_member.ordinal,last_member.ordinal)
          and greatest(first_member.ordinal,last_member.ordinal)
      and not exists (
        select 1 from public.calm_reels_v1_catalog_members active
        where active.ayah_key=historical.ayah_key
      )
  );
$range$;
revoke all on function public.calm_reels_v1_range_intersects_inactive_ayah(text,text)
  from public,anon,authenticated,service_role;
grant execute on function public.calm_reels_v1_range_intersects_inactive_ayah(text,text)
  to service_role;

do $preflight$
declare
  catalog regclass;
  untrusted_role name;
begin
  foreach catalog in array array['public.calm_reels_v1_catalog_members'::regclass,
                                 'public.calm_reels_v1_catalog_history'::regclass] loop
    if not pg_catalog.has_table_privilege('service_role',catalog,'SELECT')
      or pg_catalog.has_table_privilege('service_role',catalog,
        'INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER,MAINTAIN')
      or pg_catalog.has_any_column_privilege('service_role',catalog,'INSERT,UPDATE,REFERENCES') then
      raise exception 'Owner-v1 catalogs must be SELECT-only for service_role';
    end if;
    foreach untrusted_role in array array['anon','authenticated']::name[] loop
      if pg_catalog.has_table_privilege(untrusted_role,catalog,
          'SELECT,INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER,MAINTAIN')
        or pg_catalog.has_any_column_privilege(untrusted_role,catalog,'SELECT,INSERT,UPDATE,REFERENCES') then
        raise exception 'Owner-v1 catalogs must be inaccessible to %', untrusted_role;
      end if;
    end loop;
  end loop;
  if pg_catalog.to_regprocedure(
      'public.calm_reels_v1_claim_next_reviewed_passage(integer,text,text,text,text)') is null
    or not exists (
      select 1 from pg_catalog.pg_trigger trigger_def
      where trigger_def.tgrelid='public.calm_reels_v1_reviewed_passages'::regclass
        and trigger_def.tgname='calm_reels_v1_review_approval_lock'
        and trigger_def.tgenabled in ('O','A')
    ) then
    raise exception 'Owner-v1 review approval identity migration is required';
  end if;
  if not exists (
    select 1 from public.calm_reels_v1_cycle_state cycle
    where cycle.singleton and cycle.catalog_id='calm-reels-editorial-shortlist-v1'
      and cycle.catalog_sha256='df3eea4aefd469c838e3c9c31c58603122b8c8eaab50f0d36ef10d90a181666d'
      and cycle.total_ayahs=2211
  ) then
    raise exception 'Original owner-v1 catalog identity is unavailable';
  end if;
  -- Pin both ordered sequences as newline-separated ayah keys, independent
  -- of the JSON file hashes stored in cycle state and archives.
  if (
    select pg_catalog.encode(pg_catalog.sha256(pg_catalog.convert_to(
      pg_catalog.string_agg(ayah_key,E'\n' order by ordinal),'UTF8')),'hex')
    from public.calm_reels_v1_catalog_history
  ) is distinct from '05d4f45ab2540e9c01837ffec6e69882666ed0af16233046ddb2d6d6425eefe5'
  or (
    select pg_catalog.encode(pg_catalog.sha256(pg_catalog.convert_to(
      pg_catalog.string_agg(ayah_key,E'\n' order by ordinal),'UTF8')),'hex')
    from public.calm_reels_v1_catalog_members
  ) is distinct from '5287c2d24957d53fc30e7bae1322e340367e52d499dcec700d6be1f9af748611'
  then
    raise exception 'Original or active owner-v1 member sequence failed verification';
  end if;
  if exists (
    select 1 from public.calm_reels_v1_dispatch_claims claim
    where claim.state='CLAIMED'
      and public.calm_reels_v1_range_intersects_inactive_ayah(claim.ayah_key,claim.last_ayah_key)
  ) then
    raise exception 'Outstanding dispatch intersects owner-v1 retired ayahs';
  end if;
  if exists (
    select 1 from public.calm_reels_v1_reviewed_passages reviewed
    where public.calm_reels_v1_range_intersects_inactive_ayah(reviewed.first_ayah_key,reviewed.last_ayah_key)
  ) then
    raise exception 'Owner-reviewed passage intersects owner-v1 retired ayahs';
  end if;
end;
$preflight$;

-- Preserve the original approval-lock trigger and also refuse future approved
-- ranges that would otherwise block unrelated active singletons and pairs.
create or replace function public.calm_reels_v1_lock_review_approval()
returns trigger language plpgsql security invoker
set search_path = ''
as $review_lock$
declare
  old_key text;
  new_key text;
begin
  if tg_op <> 'INSERT' then old_key := old.first_ayah_key; end if;
  if tg_op <> 'DELETE' then
    new_key := new.first_ayah_key;
    if public.calm_reels_v1_range_intersects_inactive_ayah(new_key,new.last_ayah_key) then
      raise exception 'Owner-reviewed passage intersects owner-v1 retired ayahs';
    end if;
  end if;
  -- Sort both keys when an operator changes the first boundary.
  if old_key is not null and (new_key is null or old_key <= new_key) then
    perform pg_catalog.pg_advisory_xact_lock(pg_catalog.hashtextextended('quran-reels:review:'||old_key,0));
  end if;
  if new_key is not null and new_key is distinct from old_key then
    perform pg_catalog.pg_advisory_xact_lock(pg_catalog.hashtextextended('quran-reels:review:'||new_key,0));
  end if;
  if old_key is not null and new_key is not null and old_key > new_key then
    perform pg_catalog.pg_advisory_xact_lock(pg_catalog.hashtextextended('quran-reels:review:'||old_key,0));
  end if;
  if tg_op = 'DELETE' then return old; end if;
  return new;
end;
$review_lock$;

-- Protect direct table writes and any in-flight calls with an older RPC body.
create function public.calm_reels_v1_guard_retired_dispatch()
returns trigger language plpgsql security invoker
set search_path = ''
as $guard_dispatch$
begin
  if public.calm_reels_v1_range_intersects_inactive_ayah(new.ayah_key,new.last_ayah_key) then
    raise exception 'Dispatch intersects owner-v1 retired ayahs';
  end if;
  return new;
end;
$guard_dispatch$;
revoke all on function public.calm_reels_v1_guard_retired_dispatch()
  from public,anon,authenticated,service_role;
create trigger calm_reels_v1_retired_dispatch_guard
before insert or update of ayah_key,last_ayah_key,state on public.calm_reels_v1_dispatch_claims
for each row when (new.state='CLAIMED')
execute function public.calm_reels_v1_guard_retired_dispatch();

create function public.calm_reels_v1_guard_retired_receipt()
returns trigger language plpgsql security invoker
set search_path = ''
as $guard_receipt$
begin
  if not exists (
    select 1 from public.calm_reels_v1_catalog_members active
    where active.ayah_key=new.ayah_key
  ) then
    raise exception 'Receipt contains owner-v1 retired ayah';
  end if;
  return new;
end;
$guard_receipt$;
revoke all on function public.calm_reels_v1_guard_retired_receipt()
  from public,anon,authenticated,service_role;
create trigger calm_reels_v1_retired_receipt_guard
before insert on public.calm_reels_v1_confirmed_posts
for each row execute function public.calm_reels_v1_guard_retired_receipt();

alter table public.calm_reels_v1_cycle_state
  drop constraint calm_reels_v1_cycle_state_catalog_sha256_check,
  drop constraint calm_reels_v1_cycle_state_total_ayahs_check;
update public.calm_reels_v1_cycle_state
  set catalog_sha256='2a6a2c2d8e1b61ddf30af5eab74b64cd2091e9219a344f1361892d5d44200fae',
      total_ayahs=2209
  where singleton;
alter table public.calm_reels_v1_cycle_state
  add constraint calm_reels_v1_cycle_state_catalog_sha256_check
    check (catalog_sha256='2a6a2c2d8e1b61ddf30af5eab74b64cd2091e9219a344f1361892d5d44200fae'),
  add constraint calm_reels_v1_cycle_state_total_ayahs_check check (total_ayahs=2209);

alter table public.calm_reels_v1_completed_cycles
  drop constraint calm_reels_v1_completed_cycles_catalog_sha256_check,
  drop constraint calm_reels_v1_completed_cycles_confirmed_ayahs_check,
  add constraint calm_reels_v1_completed_cycles_catalog_identity_check
    check (
      (catalog_sha256='df3eea4aefd469c838e3c9c31c58603122b8c8eaab50f0d36ef10d90a181666d'
        and confirmed_ayahs=2211)
      or
      (catalog_sha256='2a6a2c2d8e1b61ddf30af5eab74b64cd2091e9219a344f1361892d5d44200fae'
        and confirmed_ayahs=2209)
    );

-- The cutover itself may complete a cycle whose only missing keys were retired.
-- Never advance a cycle that still has a dispatch in need of reconciliation.
do $rollover$
declare
  current_cycle public.calm_reels_v1_cycle_state%rowtype;
  active_count integer;
begin
  select * into strict current_cycle from public.calm_reels_v1_cycle_state where singleton for update;
  select count(*) into active_count
  from public.calm_reels_v1_confirmed_posts posted
  join public.calm_reels_v1_catalog_members member on member.ayah_key=posted.ayah_key
  where posted.cycle_number=current_cycle.cycle_number and posted.platform='facebook';
  if active_count = current_cycle.total_ayahs then
    if exists (
      select 1 from public.calm_reels_v1_dispatch_claims claim
      where claim.cycle_number=current_cycle.cycle_number and claim.state='CLAIMED'
    ) then
      raise exception 'Active owner-v1 cycle is complete but dispatch needs reconciliation';
    end if;
    insert into public.calm_reels_v1_completed_cycles (cycle_number,catalog_sha256,confirmed_ayahs)
      values (current_cycle.cycle_number,current_cycle.catalog_sha256,current_cycle.total_ayahs);
    update public.calm_reels_v1_cycle_state
      set cycle_number=current_cycle.cycle_number+1,started_at=now() where singleton;
  end if;
end;
$rollover$;

create or replace function public.calm_reels_v1_claim_next_ayah(
  p_cycle_number integer, p_ayah_key text, p_run_id text
) returns jsonb
language plpgsql
security invoker
set search_path = ''
as $claim$
declare
  current_cycle public.calm_reels_v1_cycle_state%rowtype;
  next_key text;
  outstanding public.calm_reels_v1_dispatch_claims%rowtype;
begin
  select * into current_cycle
  from public.calm_reels_v1_cycle_state
  where singleton=true for update;
  if not found or current_cycle.catalog_sha256 <>
    '2a6a2c2d8e1b61ddf30af5eab74b64cd2091e9219a344f1361892d5d44200fae'
    or current_cycle.total_ayahs <> 2209
    or p_cycle_number is distinct from current_cycle.cycle_number
    or p_run_id is null or length(p_run_id) not between 1 and 120 then
    raise exception 'Invalid v1 claim identity or frozen cycle';
  end if;
  select m.ayah_key into next_key
  from public.calm_reels_v1_catalog_members m
  where not exists (
    select 1 from public.calm_reels_v1_confirmed_posts receipt
    where receipt.cycle_number=current_cycle.cycle_number
      and receipt.ayah_key=m.ayah_key and receipt.platform='facebook'
  ) order by m.ordinal limit 1;
  if next_key is null or p_ayah_key is distinct from next_key then
    raise exception 'Only first pending owner ayah may be claimed';
  end if;
  select * into outstanding
  from public.calm_reels_v1_dispatch_claims c
  where c.cycle_number=current_cycle.cycle_number and c.state='CLAIMED';
  if found then
    if outstanding.run_id=p_run_id and outstanding.ayah_key=p_ayah_key then
      return pg_catalog.jsonb_build_object('state','ALREADY_CLAIMED',
        'ayah_key',next_key,'last_ayah_key',outstanding.last_ayah_key,'cycle_number',current_cycle.cycle_number);
    end if;
    raise exception 'Pending dispatch requires provider reconciliation before retry';
  end if;
  declare
    saved jsonb; end_key text := next_key;
  begin
    select r.value into saved from public.run_records r where r.run_id=p_run_id for share;
    if saved is not null then
      if next_key is distinct from ((saved->>'surah_number')||':'||(saved->>'first_ayah')) then
        raise exception 'Saved run does not start at the reserved ayah';
      end if;
      end_key := (saved->>'surah_number')||':'||(saved->>'last_ayah');
      if end_key is null or (end_key<>next_key and (
          (saved->>'last_ayah')::int <> (saved->>'first_ayah')::int+1
          or saved#>'{provenance,owner_v1,ayah_keys}' is distinct from pg_catalog.jsonb_build_array(next_key,end_key)
          or not exists (select 1 from public.calm_reels_v1_catalog_members m where m.ayah_key=end_key)
          or exists (select 1 from public.calm_reels_v1_confirmed_posts p where p.cycle_number=p_cycle_number and p.ayah_key=end_key)
      )) then raise exception 'Second ayah is not an eligible pending neighbour'; end if;
    end if;
    insert into public.calm_reels_v1_dispatch_claims (cycle_number,ayah_key,last_ayah_key,run_id)
      values (current_cycle.cycle_number,next_key,end_key,p_run_id);
    return pg_catalog.jsonb_build_object('state','CLAIMED','ayah_key',next_key,
      'last_ayah_key',end_key,'cycle_number',current_cycle.cycle_number);
  end;
end;
$claim$;
revoke all on function public.calm_reels_v1_claim_next_ayah(integer,text,text)
  from public,anon,authenticated;
grant execute on function public.calm_reels_v1_claim_next_ayah(integer,text,text)
  to service_role;

create or replace function public.calm_reels_v1_claim_next_reviewed_passage(
  p_cycle_number integer, p_first_ayah_key text, p_last_ayah_key text, p_run_id text,
  p_review_approval_sha256 text
) returns jsonb
language plpgsql security invoker
set search_path = ''
as $claim_reviewed$
declare
  current_cycle public.calm_reels_v1_cycle_state%rowtype;
  saved public.run_records%rowtype;
  next_key text;
  outstanding public.calm_reels_v1_dispatch_claims%rowtype;
  surah_n integer;
  first_n integer;
  last_n integer;
  keys text[];
  reviewed_record public.calm_reels_v1_reviewed_passages%rowtype;
  current_approval jsonb;
  current_approval_sha256 text;
begin
  -- A waiting claim needs a fresh statement snapshot after an operator commit.
  if pg_catalog.current_setting('transaction_isolation') <> 'read committed' then
    raise exception 'Review approval claim requires READ COMMITTED';
  end if;
  select * into current_cycle from public.calm_reels_v1_cycle_state
    where singleton=true for update;
  if not found or current_cycle.catalog_sha256 <>
      '2a6a2c2d8e1b61ddf30af5eab74b64cd2091e9219a344f1361892d5d44200fae'
    or current_cycle.total_ayahs <> 2209
    or p_cycle_number is distinct from current_cycle.cycle_number
    or p_run_id is null or length(p_run_id) not between 1 and 120 then
    raise exception 'Invalid frozen v1 cycle or run identity';
  end if;

  if public.calm_reels_v1_range_intersects_inactive_ayah(p_first_ayah_key,p_last_ayah_key) then
    raise exception 'Reviewed Reel range intersects owner-v1 retired ayahs';
  end if;

  select m.ayah_key into next_key from public.calm_reels_v1_catalog_members m
    where not exists (
      select 1 from public.calm_reels_v1_confirmed_posts p
      where p.cycle_number=current_cycle.cycle_number and p.ayah_key=m.ayah_key
        and p.platform='facebook'
    ) order by m.ordinal limit 1;
  if next_key is null or p_first_ayah_key is distinct from next_key then
    raise exception 'Only first pending owner ayah may be claimed';
  end if;

  -- The matching write trigger holds this lock for every operator review change.
  perform pg_catalog.pg_advisory_xact_lock(
    pg_catalog.hashtextextended('quran-reels:review:'||p_first_ayah_key,0));
  select * into reviewed_record from public.calm_reels_v1_reviewed_passages reviewed
    where reviewed.first_ayah_key=p_first_ayah_key and reviewed.last_ayah_key=p_last_ayah_key;
  if not found then
    raise exception 'No exact owner-reviewed extended Reel authorization';
  end if;
  current_approval := pg_catalog.jsonb_build_object(
    'first_ayah_key',reviewed_record.first_ayah_key,
    'last_ayah_key',reviewed_record.last_ayah_key,
    'approval_reference',reviewed_record.approval_reference,
    'reviewed_at',reviewed_record.reviewed_at);
  current_approval_sha256 := pg_catalog.encode(pg_catalog.sha256(pg_catalog.convert_to(
    pg_catalog.jsonb_build_array(reviewed_record.first_ayah_key,reviewed_record.last_ayah_key,
      reviewed_record.approval_reference,reviewed_record.reviewed_at)::text,'UTF8')),'hex');
  if p_review_approval_sha256 is null or p_review_approval_sha256 !~ '^[a-f0-9]{64}$'
    or p_review_approval_sha256 is distinct from current_approval_sha256
    or reviewed_record.approval_reference not like 'private-owner-%'
    or length(pg_catalog.btrim(reviewed_record.approval_reference)) < 9
    or reviewed_record.reviewed_at > current_date then
    raise exception 'Review approval changed or proof invalid';
  end if;

  select * into saved from public.run_records r where r.run_id=p_run_id for share;
  if not found or saved.status is distinct from 'SUCCESS'
    or saved.final_safety_passed is distinct from true
    or saved.run_kind not in ('scheduled','manual_production')
    or saved.media_key is null
    or length(saved.media_key)=0
    or saved.value->>'run_id' is distinct from p_run_id
    or saved.value->'provenance'->'owner_v1'->>'catalog_id'
      is distinct from 'calm-reels-editorial-shortlist-v1'
    or saved.value->'provenance'->'owner_v1'->>'cycle_number'
      is distinct from current_cycle.cycle_number::text
    or saved.value->'provenance'->'owner_v1'->>'editorial_selection_only'
      is distinct from 'true' then
    raise exception 'Saved final-safe owner Reel is not eligible for reservation';
  end if;
  if saved.value#>'{provenance,owner_v1,review_approval}' is distinct from current_approval
    or saved.value#>>'{provenance,owner_v1,review_approval_sha256}'
       is distinct from current_approval_sha256 then
    raise exception 'Review approval changed since generation';
  end if;
  surah_n := (saved.value->>'surah_number')::integer;
  first_n := (saved.value->>'first_ayah')::integer;
  last_n := (saved.value->>'last_ayah')::integer;
  if surah_n is null or first_n is null or last_n is null
    or surah_n not between 1 and 114 or first_n < 1
    or last_n < first_n + 2
    or p_first_ayah_key is distinct from (surah_n::text||':'||first_n::text)
    or p_last_ayah_key is distinct from (surah_n::text||':'||last_n::text)
    or saved.value->'provenance'->'owner_v1'->>'ayah_key'
      is distinct from p_first_ayah_key
    or not exists (
      select 1 from public.calm_reels_v1_reviewed_passages reviewed
      where reviewed.first_ayah_key=p_first_ayah_key
        and reviewed.last_ayah_key=p_last_ayah_key
    ) then
    raise exception 'No exact owner-reviewed extended Reel authorization';
  end if;

  select pg_catalog.array_agg(surah_n::text||':'||g.n::text order by g.n)
    into keys from pg_catalog.generate_series(first_n,last_n) as g(n);
  if keys is null
    or saved.value#>'{provenance,owner_v1,ayah_keys}'
       is distinct from pg_catalog.to_jsonb(keys)
    or exists (
      select 1 from pg_catalog.unnest(keys) as member(key)
      where not exists (
        select 1 from public.calm_reels_v1_catalog_members m
        where m.ayah_key=member.key
      ) or exists (
        select 1 from public.calm_reels_v1_confirmed_posts p
        where p.cycle_number=current_cycle.cycle_number and p.ayah_key=member.key
          and p.platform='facebook'
      ) or coalesce((saved.value#>'{provenance,owner_v1,source_sha256_by_key}'->>member.key), '')
        !~ '^[a-f0-9]{64}$'
    ) then
    raise exception 'Claim requires every unconfirmed member with a verified source';
  end if;

  select * into outstanding from public.calm_reels_v1_dispatch_claims c
    where c.cycle_number=current_cycle.cycle_number and c.state='CLAIMED';
  if found then
    if outstanding.run_id=p_run_id
      and outstanding.ayah_key=p_first_ayah_key
      and outstanding.last_ayah_key=p_last_ayah_key then
      return pg_catalog.jsonb_build_object(
        'state','ALREADY_CLAIMED','ayah_key',p_first_ayah_key,
        'last_ayah_key',p_last_ayah_key,'cycle_number',current_cycle.cycle_number,
        'review_approval_sha256',current_approval_sha256);
    end if;
    raise exception 'Pending dispatch requires independent provider reconciliation';
  end if;
  insert into public.calm_reels_v1_dispatch_claims
    (cycle_number,ayah_key,last_ayah_key,run_id)
  values (current_cycle.cycle_number,p_first_ayah_key,p_last_ayah_key,p_run_id);
  return pg_catalog.jsonb_build_object(
    'state','CLAIMED','ayah_key',p_first_ayah_key,
    'last_ayah_key',p_last_ayah_key,'cycle_number',current_cycle.cycle_number,
    'review_approval_sha256',current_approval_sha256);
end;
$claim_reviewed$;

revoke all on function public.calm_reels_v1_claim_next_reviewed_passage(integer,text,text,text,text)
  from public,anon,authenticated;
grant execute on function public.calm_reels_v1_claim_next_reviewed_passage(integer,text,text,text,text)
  to service_role;

create or replace function public.calm_reels_v1_record_verified_facebook_post(
  p_cycle_number integer,
  p_run_id text,
  p_facebook_post_id text,
  p_platform_evidence_sha256 text,
  p_verified_at timestamptz
)
returns jsonb
language plpgsql
security invoker
set search_path = ''
as $receipt$
declare
  current_cycle public.calm_reels_v1_cycle_state%rowtype;
  run_record public.run_records%rowtype;
  surah_n integer;
  first_n integer;
  last_n integer;
  ayah_keys text[];
  first_missing text;
  already_count integer;
  confirmed_count integer;
  intersects_inactive boolean;
  active_claim public.calm_reels_v1_dispatch_claims%rowtype;
begin
  select * into current_cycle
  from public.calm_reels_v1_cycle_state
  where singleton=true for update;
  if not found or current_cycle.catalog_sha256 <>
    '2a6a2c2d8e1b61ddf30af5eab74b64cd2091e9219a344f1361892d5d44200fae'
    or current_cycle.total_ayahs <> 2209 then
    raise exception 'Verified fresh catalog unavailable';
  end if;
  if p_cycle_number is distinct from current_cycle.cycle_number
    or p_run_id is null or length(p_run_id)=0
    or p_facebook_post_id is null
    or p_facebook_post_id !~ '^[1-9][0-9]{5,24}$'
    or p_platform_evidence_sha256 is null
    or p_platform_evidence_sha256 !~ '^[a-f0-9]{64}$'
    or p_verified_at is null
    or p_verified_at < current_cycle.started_at
    or p_verified_at > now() + interval '5 minutes' then
    raise exception 'Invalid or stale primary-platform receipt';
  end if;

  select * into run_record from public.run_records where run_id=p_run_id;
  if not found or run_record.run_kind not in ('scheduled','manual_production')
    or run_record.status is distinct from 'SUCCESS'
    or run_record.final_safety_passed is distinct from true
    or run_record.media_key is null
    or length(run_record.media_key)=0
    or run_record.created_at is null
    or run_record.created_at < current_cycle.started_at
    or run_record.completed_at is null
    or run_record.completed_at < current_cycle.started_at
    or run_record.value->>'facebook_status' is distinct from 'SUCCESS'
    or run_record.value->>'facebook_media_id' is distinct from p_facebook_post_id
    or run_record.value->>'buffer_post_status' is distinct from 'sent'
    or run_record.value->>'buffer_post_id' is null
    or run_record.value->>'facebook_reel_url' is null
    or run_record.value->>'media_key' is distinct from run_record.media_key
    or run_record.value->>'run_id' is distinct from p_run_id then
    raise exception 'Publication is not an independently verified current-cycle successful Reel';
  end if;

  surah_n := (run_record.value->>'surah_number')::integer;
  first_n := (run_record.value->>'first_ayah')::integer;
  last_n := (run_record.value->>'last_ayah')::integer;
  if surah_n is null or first_n is null or last_n is null
    or surah_n not between 1 and 114 or first_n < 1
    or last_n < first_n then
    raise exception 'Owner-v1 requires a valid contiguous ayah range';
  end if;
  if not exists (select 1 from public.calm_reels_v1_dispatch_claims c
     where c.cycle_number=p_cycle_number and c.run_id=p_run_id
       and c.ayah_key=(surah_n::text||':'||first_n::text)
       and c.last_ayah_key=(surah_n::text||':'||last_n::text)) then
    raise exception 'Receipt range does not match reserved passage';
  end if;
  if run_record.value->'provenance'->'owner_v1'->>'catalog_id'
       is distinct from 'calm-reels-editorial-shortlist-v1'
     or run_record.value->'provenance'->'owner_v1'->>'ayah_key'
       is distinct from (surah_n::text||':'||first_n::text)
     or run_record.value->'provenance'->'owner_v1'->>'cycle_number'
       is distinct from current_cycle.cycle_number::text
     or run_record.value->'provenance'->'owner_v1'->>'editorial_selection_only'
       is distinct from 'true'
     or run_record.value->'provenance'->'owner_v1'->'facebook_verification'->>'schema'
       is distinct from 'owner-v1-facebook-verified-delivery-v1'
     or run_record.value->'provenance'->'owner_v1'->'facebook_verification'->>'facebook_video_id'
       is distinct from p_facebook_post_id
     or run_record.value->'provenance'->'owner_v1'->'facebook_verification'->>'evidence_sha256'
       is distinct from p_platform_evidence_sha256
     or run_record.value->'provenance'->'owner_v1'->'facebook_verification'->>'buffer_post_id'
       is distinct from run_record.value->>'buffer_post_id'
     or run_record.value->'provenance'->'owner_v1'->'facebook_verification'->>'buffer_post_status'
       is distinct from 'sent'
     or run_record.value->'provenance'->'owner_v1'->'facebook_verification'->>'permalink_url'
       is distinct from run_record.value->>'facebook_reel_url'
     or (run_record.value->'provenance'->'owner_v1'->'facebook_verification'->>'verified_at')::timestamptz
       is distinct from p_verified_at
     or (run_record.value->>'facebook_published_at')::timestamptz
       is distinct from p_verified_at then
    raise exception 'External Facebook proof is not bound to the exact owner run';
  end if;

  select array_agg(surah_n::text||':'||g.n::text order by g.n)
  into ayah_keys
  from pg_catalog.generate_series(first_n,last_n) as g(n);
  if ayah_keys is null or exists (
    select 1 from pg_catalog.unnest(ayah_keys) as x(key)
    where not exists (
      select 1 from public.calm_reels_v1_catalog_history m where m.ayah_key=x.key
    )
  ) then
    raise exception 'Reel range crosses the owner historical catalog';
  end if;
  select exists (
    select 1 from pg_catalog.unnest(ayah_keys) as x(key)
    where not exists (
      select 1 from public.calm_reels_v1_catalog_members active where active.ayah_key=x.key
    )
  ) into intersects_inactive;
  -- A historical retired range can replay from immutable proof even if its old
  -- approval is no longer live. Fresh receipts still require active membership.
  if last_n > first_n + 1 and not intersects_inactive and not exists (
    select 1 from public.calm_reels_v1_reviewed_passages reviewed
    where reviewed.first_ayah_key = (surah_n::text||':'||first_n::text)
      and reviewed.last_ayah_key = (surah_n::text||':'||last_n::text)
  ) then
    raise exception 'Extended Reel range is not owner reviewed';
  end if;
  if last_n <> first_n and run_record.value#>'{provenance,owner_v1,ayah_keys}'
      is distinct from pg_catalog.to_jsonb(ayah_keys) then
    raise exception 'Exact complete passage source identity changed';
  end if;
  if last_n > first_n + 1 and exists (
    select 1 from pg_catalog.unnest(ayah_keys) as member(key)
    where coalesce((run_record.value#>'{provenance,owner_v1,source_sha256_by_key}'->>member.key), '')
      !~ '^[a-f0-9]{64}$'
  ) then
    raise exception 'Extended passage missing per-ayah source hashes';
  end if;

  -- Idempotent repeat of an EXACT already-recorded complete Reel is allowed.
  select count(*) into already_count
  from public.calm_reels_v1_confirmed_posts existing
  where existing.cycle_number=current_cycle.cycle_number
    and existing.ayah_key = any(ayah_keys)
    and existing.platform='facebook'
    and existing.run_id=p_run_id
    and existing.external_post_id=p_facebook_post_id
    and existing.media_key=run_record.media_key
    and existing.evidence_sha256=p_platform_evidence_sha256;
  if already_count=pg_catalog.cardinality(ayah_keys) then
    return pg_catalog.jsonb_build_object(
      'state','ALREADY_RECORDED','cycle_number',current_cycle.cycle_number,
      'recorded_ayah_count',pg_catalog.cardinality(ayah_keys),
      'confirmed_ayahs',(select count(*)
        from public.calm_reels_v1_confirmed_posts posted
        join public.calm_reels_v1_catalog_members member on member.ayah_key=posted.ayah_key
        where posted.cycle_number=current_cycle.cycle_number and posted.platform='facebook')
    );
  end if;
  if already_count<>0 then
    raise exception 'Partial prior delivery evidence requires manual reconciliation';
  end if;

  if intersects_inactive then
    raise exception 'Facebook receipt contains owner-v1 retired ayahs';
  end if;

  select * into active_claim
  from public.calm_reels_v1_dispatch_claims c
  where c.cycle_number=current_cycle.cycle_number
    and c.ayah_key=ayah_keys[1]
    and c.run_id=p_run_id and c.state='CLAIMED';
  if not found then
    raise exception 'Facebook receipt requires matching pre-dispatch claim';
  end if;

  select m.ayah_key into first_missing
  from public.calm_reels_v1_catalog_members m
  where not exists (
    select 1 from public.calm_reels_v1_confirmed_posts posted
    where posted.cycle_number=current_cycle.cycle_number
      and posted.ayah_key=m.ayah_key and posted.platform='facebook'
  )
  order by m.ordinal limit 1;
  if first_missing is distinct from ayah_keys[1] then
    raise exception 'Out-of-order or duplicate Reel: first missing ayah mismatch';
  end if;

  -- All ayahs of one exact approved Reel are committed atomically.
  insert into public.calm_reels_v1_confirmed_posts
    (cycle_number,ayah_key,run_id,media_key,platform,external_post_id,
     evidence_sha256,verified_at)
  select current_cycle.cycle_number,x.key,p_run_id,run_record.media_key,
         'facebook',p_facebook_post_id,p_platform_evidence_sha256,p_verified_at
  from pg_catalog.unnest(ayah_keys) as x(key);

  update public.calm_reels_v1_dispatch_claims
    set state='CONFIRMED',confirmed_at=p_verified_at
  where cycle_number=current_cycle.cycle_number
    and ayah_key=ayah_keys[1] and run_id=p_run_id and state='CLAIMED';
  if not found then
    raise exception 'Dispatch claim transition failed';
  end if;

  select count(*) into confirmed_count
  from public.calm_reels_v1_confirmed_posts posted
  join public.calm_reels_v1_catalog_members member on member.ayah_key=posted.ayah_key
  where posted.cycle_number=current_cycle.cycle_number and posted.platform='facebook';
  if confirmed_count>current_cycle.total_ayahs then
    raise exception 'More verified posts than owner catalogue';
  end if;
  if confirmed_count=current_cycle.total_ayahs then
    -- Atomic rollover; preserves previous-cycle receipts and every video.
    insert into public.calm_reels_v1_completed_cycles
      (cycle_number,catalog_sha256,confirmed_ayahs)
    values (current_cycle.cycle_number,current_cycle.catalog_sha256,current_cycle.total_ayahs);
    update public.calm_reels_v1_cycle_state
      set cycle_number=current_cycle.cycle_number+1,started_at=now()
      where singleton=true;
    return pg_catalog.jsonb_build_object(
      'state','ROLLED_OVER','cycle_number',current_cycle.cycle_number+1,
      'confirmed_ayahs',0,'total_ayahs',current_cycle.total_ayahs,
      'recorded_ayah_count',pg_catalog.cardinality(ayah_keys));
  end if;
  return pg_catalog.jsonb_build_object(
    'state','RECORDED','cycle_number',current_cycle.cycle_number,
    'confirmed_ayahs',confirmed_count,'total_ayahs',current_cycle.total_ayahs,
    'recorded_ayah_count',pg_catalog.cardinality(ayah_keys));
end;
$receipt$;

revoke all on function public.calm_reels_v1_record_verified_facebook_post(
  integer,text,text,text,timestamptz) from public,anon,authenticated;
grant execute on function public.calm_reels_v1_record_verified_facebook_post(
  integer,text,text,text,timestamptz) to service_role;

notify pgrst, 'reload schema';
