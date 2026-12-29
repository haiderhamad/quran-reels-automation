-- Apply as one transaction with generation paused. The frozen membership and
-- verified-receipt count never change when a candidate is held or released.
create table public.calm_reels_v1_slot_attempts (
  run_id text not null references public.run_records(run_id),
  attempt integer not null check (attempt between 1 and 32),
  cycle_number integer not null check (cycle_number > 0),
  ayah_keys text[] not null check (cardinality(ayah_keys) > 0),
  duration_ms integer not null check (duration_ms > 0),
  min_ms integer not null,
  max_ms integer not null,
  review_sha256 text,
  layout jsonb,
  outcome text not null check (outcome in ('HELD','DISPATCH')),
  reason text,
  attempted_at timestamptz not null default clock_timestamp(),
  review_due_at timestamptz,
  released_at timestamptz,
  release_reason text,
  primary key (run_id,attempt),
  check ((outcome='HELD')=(reason is not null)),
  check ((released_at is null)=(release_reason is null))
);
alter table public.calm_reels_v1_slot_attempts enable row level security;
revoke all on public.calm_reels_v1_slot_attempts from public,anon,authenticated,service_role;
grant select,insert on public.calm_reels_v1_slot_attempts to service_role;
create unique index calm_reels_v1_one_slot_dispatch
  on public.calm_reels_v1_slot_attempts(run_id) where outcome='DISPATCH';
create index calm_reels_v1_active_holds
  on public.calm_reels_v1_slot_attempts(cycle_number) where outcome='HELD' and released_at is null;

create view public.calm_reels_v1_available_members with (security_invoker=true) as
select m.ordinal,m.ayah_key from public.calm_reels_v1_catalog_members m
where not exists (
  select from public.calm_reels_v1_slot_attempts a
  join public.calm_reels_v1_cycle_state c on c.singleton and c.cycle_number=a.cycle_number
  where a.outcome='HELD' and a.released_at is null and m.ayah_key=any(a.ayah_keys)
);
revoke all on public.calm_reels_v1_available_members from public,anon,authenticated,service_role;
grant select on public.calm_reels_v1_available_members to service_role;

-- Change only the first-pending lookup in the three installed RPCs. Require
-- exactly one matching statement per RPC and abort on different predecessors.
-- The membership, proof, receipt replay and rollover checks retain the full list.
do $upgrade$
declare
  sig regprocedure;
  definition text;
  filtered text;
  source_digest text;
  lookup constant text := '(select m[.]ayah_key into (next_key|first_missing)[[:space:]]+from public[.])calm_reels_v1_catalog_members m';
begin
  lock table public.calm_reels_v1_cycle_state, public.calm_reels_v1_dispatch_claims in access exclusive mode nowait;
  if exists (select from public.calm_reels_v1_dispatch_claims where state='CLAIMED') then
    raise exception 'Reconcile outstanding owner dispatch before cutover';
  end if;
  foreach sig in array array[
    'public.calm_reels_v1_claim_next_ayah(integer,text,text)'::regprocedure,
    'public.calm_reels_v1_claim_next_reviewed_passage(integer,text,text,text,text)'::regprocedure,
    'public.calm_reels_v1_record_verified_facebook_post(integer,text,text,text,timestamptz)'::regprocedure
  ] loop
    definition := pg_catalog.pg_get_functiondef(sig);
    -- Exact PL/pgSQL bodies from 20261127153004. Fail rather than
    -- transplanting an unreviewed local modification or a stale predecessor.
    select encode(sha256(convert_to(p.prosrc,'UTF8')),'hex') into source_digest
      from pg_catalog.pg_proc p where p.oid=sig and not p.prosecdef and p.proconfig=array['search_path=""'];
    if source_digest is null or source_digest not in (
      '9c25a0e0d1aace698a5107570e94ea33923b9a7d5ce69b7a06f0fec06e0a4057',
      '5114c0bdaa1363e13978724ea615a0d8cfad4c0d4c8e126ed98d1e63879a6695',
      '69e8ab388264546f4a87371344331620d5e342994fc62e33dbeba672841dc305'
    ) or pg_catalog.regexp_count(definition,lookup)<>1
        or position('2a6a2c2d8e1b61ddf30af5eab74b64cd2091e9219a344f1361892d5d44200fae' in definition)=0 then
      raise exception 'Unexpected owner-v1 RPC predecessor %',sig;
    end if;
    filtered := pg_catalog.regexp_replace(definition,lookup,'\1calm_reels_v1_available_members m');
    execute filtered;
  end loop;
end;
$upgrade$;

-- Both the hold RPC and the dispatch trigger execute under the same cycle
-- lock as the receipt RPC. No hold/release can reorder an outstanding claim.
create function public.calm_reels_v1_validate_attempt()
returns trigger language plpgsql security invoker set search_path='' as $note$
declare
  p_run_id text := new.run_id;
  p_cycle integer := new.cycle_number;
  p_keys text[] := new.ayah_keys;
  p_reason text := new.reason;
  p_duration_ms integer := new.duration_ms;
  p_dispatch boolean := new.outcome='DISPATCH';
  r public.run_records%rowtype;
  cfg jsonb;
  owner jsonb;
  first_key text;
  minimum_ms numeric;
  maximum_ms numeric;
  long_window_ok boolean := false;
  approval text;
  expected_attempt integer;
  editorial_issues constant jsonb :=
    '{"5:104":"source","57:18":"source","40:56":"source","25:70":"source","7:30":"source","22:15":"context"}'::jsonb;
  review public.calm_reels_v1_reviewed_passages%rowtype;
begin
  if current_setting('transaction_isolation') <> 'read committed' then
    raise exception 'Owner attempts require READ COMMITTED';
  end if;
  perform from public.calm_reels_v1_cycle_state where singleton and cycle_number=p_cycle
    and catalog_sha256='2a6a2c2d8e1b61ddf30af5eab74b64cd2091e9219a344f1361892d5d44200fae'
    and total_ayahs=2209 for update;
  if not found or exists(select from public.calm_reels_v1_dispatch_claims where state='CLAIMED' or run_id=p_run_id)
      or exists(select from public.buffer_publication_claims where run_id=p_run_id) then
    raise exception 'Cycle mismatch or prior dispatch' using errcode='22023';
  end if;
  select * into r from public.run_records where run_id=p_run_id for update;
  if not found or r.run_kind not in ('scheduled','manual_production')
      or r.value->>'run_id' is distinct from p_run_id
      or r.value->>'facebook_status' is distinct from 'NOT_ATTEMPTED'
      or r.value->>'instagram_status' is distinct from 'NOT_ATTEMPTED'
      or coalesce(r.value->>'buffer_post_id',r.value->>'facebook_media_id',r.value->>'instagram_media_id') is not null then
    raise exception 'Missing or possibly sent run' using errcode='22023';
  end if;
  select value into cfg from public.app_config where singleton for share;
  minimum_ms := (cfg->>'min_duration_seconds')::numeric*1000;
  maximum_ms := (cfg->>'max_duration_seconds')::numeric*1000;
  if minimum_ms is null or maximum_ms is null or minimum_ms<10000 or maximum_ms<minimum_ms or maximum_ms>70000
      or cfg->'facebook_enabled' is distinct from 'true'::jsonb
      or cfg->'instagram_enabled' is distinct from 'true'::jsonb
      or cfg->'reciter_reuse_confirmed' is distinct from 'true'::jsonb then
    raise exception 'Publication settings unavailable or changed' using errcode='22023';
  end if;
  if r.run_kind='scheduled' and (
      cfg->'automation_enabled' is distinct from 'true'::jsonb
      or not exists(select from jsonb_array_elements(cfg->'publishing_schedule') s
                    where s->>'id'=r.schedule_slot_id and s->'enabled'='true'::jsonb)
      or p_run_id is distinct from 'scheduled_'||to_char(r.berlin_date,'YYYYMMDD')||'_'||r.schedule_slot_id
      or not exists(select from public.scheduler_claims s
                    where s.berlin_date=r.berlin_date and s.slot_id=r.schedule_slot_id and s.run_id=p_run_id
                    and s.status in ('CLAIMED','DISPATCHED')
                    and (s.value->>'claimed_at')::timestamptz between clock_timestamp()-interval '45 minutes' and clock_timestamp()
                    for share)
  ) then raise exception 'Missing, expired or changed slot' using errcode='22023'; end if;

  select m.ayah_key into first_key from public.calm_reels_v1_available_members m
    where not exists(select from public.calm_reels_v1_confirmed_posts f
      where f.cycle_number=p_cycle and f.ayah_key=m.ayah_key and f.platform='facebook')
    order by m.ordinal limit 1;
  select 1+count(*) into expected_attempt from public.calm_reels_v1_slot_attempts where run_id=p_run_id;
  if first_key is null or first_key is distinct from p_keys[1] or expected_attempt>32
      or (not p_dispatch and new.attempt is distinct from expected_attempt)
      or new.released_at is not null or new.release_reason is not null
      or p_keys is distinct from array(select split_part(first_key,':',1)||':'||
          (split_part(first_key,':',2)::int+i) from generate_series(0,cardinality(p_keys)-1) i)
      or p_duration_ms is null or p_duration_ms<=0
      or exists(select from public.calm_reels_v1_slot_attempts a where a.run_id=p_run_id
           and (a.cycle_number<>p_cycle or a.outcome<>'HELD' or a.released_at is not null or a.ayah_keys && p_keys))
      or exists(select from unnest(p_keys) k where
        not exists(select from public.calm_reels_v1_available_members m where m.ayah_key=k)
        or exists(select from public.calm_reels_v1_confirmed_posts f where f.cycle_number=p_cycle and f.ayah_key=k))
  then raise exception 'Stale or ineligible owner attempt' using errcode='22023'; end if;

  -- A new review can begin before this selection and extend into it.
  -- Serialize every possible starting key using the review writer's locks.
  perform pg_advisory_xact_lock(hashtextextended('quran-reels:review:'||m.ayah_key,0))
    from public.calm_reels_v1_catalog_members m
    where split_part(m.ayah_key,':',1)=split_part(first_key,':',1)
      and split_part(m.ayah_key,':',2)::int<=split_part(p_keys[cardinality(p_keys)],':',2)::int
    order by m.ayah_key;
  for review in select * from public.calm_reels_v1_reviewed_passages rp
    where exists(select from unnest(p_keys) k where split_part(k,':',1)=split_part(rp.first_ayah_key,':',1)
        and split_part(k,':',2)::int between split_part(rp.first_ayah_key,':',2)::int and split_part(rp.last_ayah_key,':',2)::int)
  loop
    if approval is not null or p_keys is distinct from array(
      select split_part(review.first_ayah_key,':',1)||':'||i from generate_series(
        split_part(review.first_ayah_key,':',2)::int,split_part(review.last_ayah_key,':',2)::int) i
    ) then raise exception 'Cannot split a reviewed passage' using errcode='22023'; end if;
    approval := encode(sha256(convert_to(jsonb_build_array(review.first_ayah_key,review.last_ayah_key,
      review.approval_reference,review.reviewed_at)::text,'UTF8')),'hex');
  end loop;
  if new.review_sha256 is distinct from approval
      or (approval is null and cardinality(p_keys) > (case when p_dispatch or new.layout is not null then 2 else 1 end)) then
    raise exception 'Review changed' using errcode='22023';
  end if;

  -- Opt-in, complete Read 92 singletons only. Preserve the configured maximum in the audit row.
  owner := r.value#>'{provenance,owner_v1}';
  if maximum_ms=70000 and (
          p_duration_ms between 70001 and 90000
          or (p_keys=array['24:31'] and p_duration_ms=101341))
      and (not p_dispatch or (
          r.value#>>'{provenance,subtitle_ayahs,0,subtitle_mode}'='CATALOG_WORD_SYNC'
          and r.value#>>'{provenance,subtitle_ayahs,0,verse_key}'=first_key))
      and exists (
        select 1 from (values
      ('10:24', 573260, 646000, '485ef78c4733891fb9dd8ec9b6d0d14ba58c862b184ae278c449aa9579e5c2f5'),
      ('22:5', 69920, 158380, '5deeed0999dadf6a11e86a758b75a8e7f4fd39a31b5cf366df84af46603c0c0d'),
      ('24:31', 523559, 624900, 'aa3b7e4192581c92bd811bb5a5ed04fb5d5e64985828a532cb7b5a0e63b4271a'),
      ('24:61', 1375480, 1454300, 'aa3b7e4192581c92bd811bb5a5ed04fb5d5e64985828a532cb7b5a0e63b4271a'),
      ('2:187', 4098020, 4168260, 'd390ae18bf320e6073e4736a72e8dd4a24ea363a80ab4696281e2b990d2aeb25'),
      ('2:259', 6236440, 6307320, 'd390ae18bf320e6073e4736a72e8dd4a24ea363a80ab4696281e2b990d2aeb25'),
      ('33:50', 968500, 1042400, '3d8fd4af5452ae213f0776a91b0cbc9a1a11a56b8b5436a63d9bd218d1d19bf2'),
      ('4:23', 661240, 733480, '1c7f63838cf665b7fcc8a2533c75de126b4c6cd4ae7838fbef6791c0f9592449'),
      ('58:22', 463360, 541832, '4abf525a26695b0d3848e4c9cf4b481c05ab65cd59aa04dfc88e8134f39fe574'),
      ('5:6', 234920, 308640, '48332d99dea45700384c918707361c33162fdb5f31941fd6e3950935cb7139c3')
        ) as w(verse_key,start_ms,end_ms,digest)
        where p_keys=array[w.verse_key] and p_duration_ms=w.end_ms-w.start_ms
          and (case when p_dispatch then owner else new.layout end)->'long_owner_window'
              =jsonb_build_object('read_id',92,'clip_start_ms',w.start_ms,'end_ms',w.end_ms,
                                  'recording_sha256',w.digest)
      ) then
    long_window_ok := true;
  end if;

  if p_dispatch then
    if editorial_issues ?| p_keys then
      raise exception 'Editorial review required' using errcode='22023';
    end if;
    if new.layout is not null or r.status<>'SUCCESS' or r.final_safety_passed is distinct from true or nullif(r.media_key,'') is null
        or r.value->>'media_key' is distinct from r.media_key
        or owner->>'catalog_id' is distinct from 'calm-reels-editorial-shortlist-v1'
        or owner->>'cycle_number' is distinct from p_cycle::text or owner->>'ayah_key' is distinct from first_key
        or owner->'editorial_selection_only' is distinct from 'true'::jsonb
        or owner->'ayah_keys' is distinct from to_jsonb(p_keys)
        or exists(select from unnest(p_keys) k where coalesce(owner->'source_sha256_by_key'->>k,'') !~ '^[a-f0-9]{64}$')
        or (p_duration_ms not between minimum_ms and maximum_ms and not long_window_ok and not (
          p_keys=array['1:1'] and p_duration_ms=2940 and owner->'source_audio_window' @>
            '{"clip_start_ms":100,"annotated_start_ms":300,"end_ms":3240,"recording_sha256":"08237b30a2fcdabe9df6633208442395b5bbb0cd0e612f15bb43de5d0ed72a33"}'::jsonb is true))
    then raise exception 'Invalid final-safe duration or owner identity' using errcode='22023'; end if;
  elsif r.run_kind<>'scheduled' or r.status<>'STARTED' or r.media_key is not null
      or p_reason is null then
    raise exception 'Only measured pre-media failures may be held' using errcode='22023';
  elsif p_reason='OWNER_V1_EDITORIAL_REVIEW' then
    if not exists (select from unnest(p_keys) k where editorial_issues ? k
      and new.layout=jsonb_build_object('verse_key',k,'issue',editorial_issues->>k))
    then raise exception 'Missing editorial review evidence' using errcode='22023'; end if;
  elsif p_reason='OWNER_V1_BACKGROUND_COVERAGE' then
    if (p_duration_ms not between minimum_ms and maximum_ms and not long_window_ok)
        or new.layout is distinct from (jsonb_build_object('verse_key',first_key,'issue','coverage')
          || case when long_window_ok then jsonb_build_object('long_owner_window',new.layout->'long_owner_window') else '{}'::jsonb end)
    then raise exception 'Invalid background coverage evidence' using errcode='22023'; end if;
  elsif p_reason='OWNER_V1_WORD_TIMING_REFUSED' then
    if p_duration_ms not between minimum_ms and maximum_ms and not long_window_ok
        or (new.layout->>'verse_key'=any(p_keys)) is not true
        or (new.layout->>'issue' in ('window','weak','boundary')) is not true
        or (new.layout->>'bundle' ~ '^[0-9a-f]{64}$') is not true
    then raise exception 'Missing word timing evidence' using errcode='22023'; end if;
  elsif p_reason='OWNER_V1_MEASURED_LAYOUT_OVERFLOW' then
    if p_duration_ms not between minimum_ms and maximum_ms and not long_window_ok
        or (new.layout->>'verse_key'=any(p_keys)) is not true
        or (new.layout->>'language' in ('en','de','ar')) is not true
        or (jsonb_typeof(new.layout->'required_lines')='number'
            and jsonb_typeof(new.layout->'allowed_lines')='number'
            and (new.layout->>'allowed_lines')::integer>0
            and (new.layout->>'required_lines')::integer>(new.layout->>'allowed_lines')::integer) is not true
    then raise exception 'No measured line overflow' using errcode='22023'; end if;
  elsif new.layout is not null or p_duration_ms between minimum_ms and maximum_ms
      or p_reason not in ('OWNER_V1_EXACT_DURATION_OUT_OF_RANGE','OWNER_V1_EXACT_DURATION_BELOW_MINIMUM') then
    raise exception 'No measured duration refusal' using errcode='22023';
  end if;
  new.attempt := expected_attempt;
  new.attempted_at := clock_timestamp();
  new.min_ms := minimum_ms;
  new.max_ms := maximum_ms;
  new.review_due_at := case when not p_dispatch then now()+interval '1 day' end;
  return new;
end;
$note$;
revoke all on function public.calm_reels_v1_validate_attempt() from public,anon,authenticated;
create trigger calm_reels_v1_validate_attempt before insert on public.calm_reels_v1_slot_attempts
  for each row execute function public.calm_reels_v1_validate_attempt();

create function public.calm_reels_v1_hold_candidate(
  p_run_id text,p_cycle integer,p_attempt integer,p_keys text[],p_reason text,p_duration_ms integer,p_review_sha256 text,
  p_layout jsonb default null
) returns jsonb language plpgsql security invoker set search_path='' as $hold$
begin
  insert into public.calm_reels_v1_slot_attempts
    (run_id,attempt,cycle_number,ayah_keys,duration_ms,review_sha256,outcome,reason,layout)
  values (p_run_id,p_attempt,p_cycle,p_keys,p_duration_ms,p_review_sha256,'HELD',p_reason,p_layout);
  return jsonb_build_object('state','HELD','run_id',p_run_id,'cycle',p_cycle,'attempt',p_attempt,'keys',p_keys);
end;
$hold$;
revoke all on function public.calm_reels_v1_hold_candidate(text,integer,integer,text[],text,integer,text,jsonb)
  from public,anon,authenticated;
grant execute on function public.calm_reels_v1_hold_candidate(text,integer,integer,text[],text,integer,text,jsonb) to service_role;

create function public.calm_reels_v1_guard_attempt() returns trigger
language plpgsql security invoker set search_path='' as $guard$
declare
  owner jsonb;
  keys text[];
begin
  select value#>'{provenance,owner_v1}' into owner from public.run_records where run_id=new.run_id for share;
  select array_agg(split_part(new.ayah_key,':',1)||':'||i order by i) into keys
    from generate_series(split_part(new.ayah_key,':',2)::int,split_part(new.last_ayah_key,':',2)::int) i;
  insert into public.calm_reels_v1_slot_attempts
    (run_id,cycle_number,ayah_keys,duration_ms,review_sha256,outcome)
  values (new.run_id,new.cycle_number,keys,(owner->>'audio_duration_ms')::int,
    owner->>'review_approval_sha256','DISPATCH');
  return new;
end;
$guard$;
revoke all on function public.calm_reels_v1_guard_attempt() from public,anon,authenticated;
create trigger calm_reels_v1_slot_attempt_guard before insert on public.calm_reels_v1_dispatch_claims
  for each row execute function public.calm_reels_v1_guard_attempt();

-- A second reconciler can read ACCEPTED before the first saves SUCCESS.
-- PostgreSQL locks the row before evaluating this trigger, including for
-- ON CONFLICT DO UPDATE. Freeze the first verified proof even if the
-- separate receipt RPC has not committed. Instagram checkpoints stay writable.
create function public.calm_reels_v1_freeze_facebook_proof() returns trigger
language plpgsql security invoker set search_path='' as $freeze$
declare
  independent_fields constant text[] := array[
    'instagram_status','instagram_media_id','instagram_failure_reason','stage'
  ];
begin
  if tg_op='DELETE' or
      row(new.run_id,new.run_kind,new.berlin_date,new.schedule_slot_id,new.status,
          new.final_safety_passed,new.media_key,new.completed_at,new.value-independent_fields)
      is distinct from
      row(old.run_id,old.run_kind,old.berlin_date,old.schedule_slot_id,old.status,
          old.final_safety_passed,old.media_key,old.completed_at,old.value-independent_fields)
  then raise exception 'Owner Facebook verification is immutable' using errcode='23514'; end if;
  return new;
end;
$freeze$;
revoke all on function public.calm_reels_v1_freeze_facebook_proof() from public,anon,authenticated;
create trigger calm_reels_v1_freeze_facebook_proof before update or delete on public.run_records
  for each row when (old.value->>'facebook_status'='SUCCESS'
    and old.value#>>'{provenance,owner_v1,facebook_verification,schema}'='owner-v1-facebook-verified-delivery-v1')
  execute function public.calm_reels_v1_freeze_facebook_proof();

-- DBA-only explicit release after correction. Retain the original evidence.
create function public.calm_reels_v1_release_hold(p_run_id text,p_attempt integer,p_reason text)
returns void language plpgsql security invoker set search_path='' as $release$
declare current_cycle integer;
begin
  select cycle_number into current_cycle from public.calm_reels_v1_cycle_state where singleton for update;
  if current_setting('transaction_isolation')<>'read committed' or nullif(btrim(p_reason),'') is null
      or exists(select from public.calm_reels_v1_dispatch_claims where state='CLAIMED')
  then raise exception 'Reconciliation and correction evidence required'; end if;
  update public.calm_reels_v1_slot_attempts set released_at=clock_timestamp(),release_reason=p_reason
    where run_id=p_run_id and attempt=p_attempt and cycle_number=current_cycle and outcome='HELD' and released_at is null;
  if not found then raise exception 'Active hold not found'; end if;
end;
$release$;
revoke all on function public.calm_reels_v1_release_hold(text,integer,text) from public,anon,authenticated,service_role;
notify pgrst,'reload schema';
