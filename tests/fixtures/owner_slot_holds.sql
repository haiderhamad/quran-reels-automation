-- Disposable new-install PostgreSQL only. Run as service_role in a transaction and roll back.
do $test$
declare
  slot_day date := (now() at time zone 'Europe/Berlin')::date;
  rid text := 'scheduled_' || to_char(slot_day,'YYYYMMDD') || '_morning';
  owner jsonb;
  rec jsonb;
  result jsonb;
  unit text[] := array['1:3'];
  approved jsonb;
  approval text;
  layout_keys text[] := array['1:3','1:4'];
  expected text;
  next_key text;
  confirmation_time timestamptz;
begin
  if current_user <> 'service_role' or inet_server_addr() is not null or current_setting('listen_addresses') <> ''
      or exists(select from public.run_records) or exists(select from public.app_config)
      or exists(select from public.calm_reels_v1_dispatch_claims) then
    raise exception 'Use a fresh offline fixture';
  end if;
  insert into public.app_config(singleton,schema_version,value) values (true,1,
    '{"automation_enabled":true,"facebook_enabled":true,"instagram_enabled":true,"reciter_reuse_confirmed":true,
       "min_duration_seconds":10,"max_duration_seconds":70,"publishing_schedule":[{"id":"morning","enabled":true}]}');
  insert into public.scheduler_claims(berlin_date,slot_id,run_id,status,value)
    values(slot_day,'morning',rid,'DISPATCHED',jsonb_build_object('claimed_at',now()));
  rec := jsonb_build_object('run_id',rid,'facebook_status','NOT_ATTEMPTED','instagram_status','NOT_ATTEMPTED');
  insert into public.run_records(run_id,run_kind,berlin_date,schedule_slot_id,status,value)
    values(rid,'scheduled',slot_day,'morning','STARTED',rec);
  begin
    insert into public.run_records(run_id,run_kind,berlin_date,schedule_slot_id,status,value)
      values('other','scheduled',slot_day,'morning','STARTED',rec);
    raise exception 'Second run accepted';
  exception when unique_violation then null;
  end;
  begin
    perform public.calm_reels_v1_hold_candidate(rid,1,1,array['1:1'],'OWNER_V1_EXACT_DURATION_OUT_OF_RANGE',70000,null);
    raise exception 'Eligible duration was held';
  exception when sqlstate '22023' then null;
  end;
  result := public.calm_reels_v1_hold_candidate(rid,1,1,array['1:1'],'OWNER_V1_EXACT_DURATION_OUT_OF_RANGE',70001,null);
  if result->>'state' is distinct from 'HELD' then raise exception 'Missing hold'; end if;
  if exists (select from public.calm_reels_v1_confirmed_posts) then raise exception 'Hold counted'; end if;

  select to_jsonb(p),encode(sha256(convert_to(jsonb_build_array(p.first_ayah_key,p.last_ayah_key,
      p.approval_reference,p.reviewed_at)::text,'UTF8')),'hex') into approved,approval
    from public.calm_reels_v1_reviewed_passages p where p.first_ayah_key='1:3' and p.last_ayah_key='1:7';
  if found then
    unit := array['1:3','1:4','1:5','1:6','1:7'];
    layout_keys := unit;
    begin
      perform public.calm_reels_v1_hold_candidate(rid,1,2,array['1:3','1:4'],'OWNER_V1_MEASURED_LAYOUT_OVERFLOW',12880,
        null,'{"verse_key":"1:4","language":"en","allowed_lines":2,"required_lines":3}');
      raise exception 'Reviewed unit split';
    exception when sqlstate '22023' then null;
    end;
  end if;
  begin
    begin
      perform public.calm_reels_v1_hold_candidate(rid,1,2,array['1:3','1:5'],'OWNER_V1_MEASURED_LAYOUT_OVERFLOW',12880,
        null,'{"verse_key":"1:5","language":"en","allowed_lines":2,"required_lines":3}');
      raise exception 'Discontinuous layout hold accepted';
    exception when sqlstate '22023' then null;
    end;
    result := public.calm_reels_v1_hold_candidate(rid,1,2,layout_keys,'OWNER_V1_MEASURED_LAYOUT_OVERFLOW',12880,
      approval,'{"verse_key":"1:4","language":"en","allowed_lines":2,"required_lines":3}');
    if exists(select from public.calm_reels_v1_available_members where ayah_key=any(layout_keys)) then
      raise exception 'Layout hold split a pair';
    end if;
    for n in 3..32 loop
      select ayah_key into strict next_key from public.calm_reels_v1_available_members order by ordinal limit 1;
      result := public.calm_reels_v1_hold_candidate(rid,1,n,array[next_key],'OWNER_V1_EXACT_DURATION_BELOW_MINIMUM',9000,null);
      if result->>'state' is distinct from 'HELD' then raise exception 'Missing hold %',n; end if;
    end loop;
    select ayah_key into strict next_key from public.calm_reels_v1_available_members order by ordinal limit 1;
    begin
      perform public.calm_reels_v1_hold_candidate(rid,1,33,array[next_key],'OWNER_V1_EXACT_DURATION_BELOW_MINIMUM',9000,null);
      raise exception 'Attempt 33 accepted';
    exception when sqlstate '22023' then null;
    end;
    raise sqlstate 'ZX001'; -- Restore only the first hold.
  exception when sqlstate 'ZX001' then null;
  end;

  begin
    begin
      perform public.calm_reels_v1_hold_candidate(rid,1,2,layout_keys,'OWNER_V1_EDITORIAL_REVIEW',12880,
        approval,'{"verse_key":"5:104","issue":"source"}');
      raise exception 'Unrelated editorial issue accepted';
    exception when sqlstate '22023' then null;
    end;
    begin
      perform public.calm_reels_v1_hold_candidate(rid,1,2,layout_keys,'OWNER_V1_BACKGROUND_COVERAGE',12880,
        approval,'{"verse_key":"1:3","issue":"provider"}');
      raise exception 'Provider failure accepted';
    exception when sqlstate '22023' then null;
    end;
    result := public.calm_reels_v1_hold_candidate(rid,1,2,layout_keys,'OWNER_V1_BACKGROUND_COVERAGE',12880,
      approval,'{"verse_key":"1:3","issue":"coverage"}');
    if result->>'state' is distinct from 'HELD' then raise exception 'Missing background hold'; end if;
    raise sqlstate 'ZX001';
  exception when sqlstate 'ZX001' then null;
  end;

  begin
    begin
      perform public.calm_reels_v1_hold_candidate(rid,1,2,layout_keys,'OWNER_V1_WORD_TIMING_REFUSED',12880,
        approval,'{"verse_key":"1:4","issue":"weak"}');
      raise exception 'Timing hold without bundle accepted';
    exception when sqlstate '22023' then null;
    end;
    result := public.calm_reels_v1_hold_candidate(rid,1,2,layout_keys,'OWNER_V1_WORD_TIMING_REFUSED',12880,
      approval,jsonb_build_object('verse_key','1:4','issue','weak','bundle',repeat('a',64)));
    if result->>'state' is distinct from 'HELD'
        or exists(select from public.calm_reels_v1_available_members where ayah_key=any(layout_keys)) then
      raise exception 'Timing hold did not reserve the entire selection';
    end if;
    raise sqlstate 'ZX001';
  exception when sqlstate 'ZX001' then null;
  end;

  -- Respect the installation's unchanged registry, including a complete reviewed opening.
  owner := jsonb_build_object('catalog_id','calm-reels-editorial-shortlist-v1','cycle_number',1,
    'ayah_key','1:3','ayah_keys',unit,'source_sha256_by_key',(select jsonb_object_agg(k,repeat('a',64)) from unnest(unit) k),
    'editorial_selection_only',true,'audio_duration_ms',10000);
  if approval is not null then
    owner := owner || jsonb_build_object('review_approval',approved,'review_approval_sha256',approval);
  end if;
  rec := rec || jsonb_build_object('surah_number',1,'first_ayah',3,'last_ayah',2+cardinality(unit),
    'media_key','fixture.mp4','provenance',jsonb_build_object('owner_v1',owner));
  update public.run_records set status='SUCCESS',final_safety_passed=true,media_key='fixture.mp4',completed_at=now(),value=rec
    where run_id=rid;
  foreach expected in array array['CLAIMED','ALREADY_CLAIMED'] loop
    result := case when approval is null then public.calm_reels_v1_claim_next_ayah(1,'1:3',rid)
      else public.calm_reels_v1_claim_next_reviewed_passage(1,'1:3','1:7',rid,approval) end;
    if result->>'state' is distinct from expected then raise exception 'Unexpected claim result %',result; end if;
  end loop;
  begin
    perform public.calm_reels_v1_hold_candidate(rid,1,2,array['1:3'],'OWNER_V1_EXACT_DURATION_BELOW_MINIMUM',9000,null);
    raise exception 'Post-claim hold accepted';
  exception when sqlstate '22023' then null;
  end;
  confirmation_time := clock_timestamp();
  owner := owner || jsonb_build_object('facebook_verification',jsonb_build_object(
    'schema','owner-v1-facebook-verified-delivery-v1','facebook_video_id','12345678','evidence_sha256',repeat('c',64),
    'buffer_post_id','buffer-1','buffer_post_status','sent','permalink_url','https://www.facebook.com/reel/12345678',
    'verified_at',confirmation_time));
  update public.run_records set value=rec || jsonb_build_object('facebook_status','SUCCESS','facebook_media_id','12345678',
    'facebook_reel_url','https://www.facebook.com/reel/12345678','buffer_post_status','sent','buffer_post_id','buffer-1',
    'facebook_published_at',confirmation_time,'provenance',jsonb_build_object('owner_v1',owner)) where run_id=rid;
  -- A delayed reconciler can still have an ACCEPTED snapshot when this
  -- SUCCESS proof is awaiting its receipt. The first proof must win.
  begin
    update public.run_records set value=rec || '{"facebook_status":"ACCEPTED"}'::jsonb where run_id=rid;
    raise exception 'Pending proof was discarded';
  exception when sqlstate '23514' then null;
  end;
  result := public.calm_reels_v1_record_verified_facebook_post(1,rid,'12345678',repeat('c',64),confirmation_time);
  if result->>'confirmed_ayahs' is distinct from cardinality(unit)::text then raise exception 'Receipt not recorded'; end if;
  result := public.calm_reels_v1_record_verified_facebook_post(1,rid,'12345678',repeat('c',64),confirmation_time);
  if result->>'state' is distinct from 'ALREADY_RECORDED' then raise exception 'Duplicate receipt'; end if;
  -- Mirror the worker's PostgREST merge-duplicates write with a different
  -- verification digest. It must not invalidate an already committed receipt.
  begin
    insert into public.run_records(run_id,run_kind,berlin_date,schedule_slot_id,status,value)
      select run_id,run_kind,berlin_date,schedule_slot_id,status,
        jsonb_set(value,'{provenance,owner_v1,facebook_verification,evidence_sha256}',to_jsonb(repeat('e',64)))
      from public.run_records where run_id=rid
      on conflict(run_id) do update set value=excluded.value;
    raise exception 'Stale upsert changed the proof after receipt';
  exception when sqlstate '23514' then null;
  end;
  update public.run_records set value=value || '{"instagram_status":"SUCCESS"}'::jsonb where run_id=rid;
  if not exists (select from public.run_records where run_id=rid and value->>'instagram_status'='SUCCESS'
      and value#>>'{provenance,owner_v1,facebook_verification,evidence_sha256}'=repeat('c',64)) then
    raise exception 'Independent Instagram checkpoint was blocked or original proof changed';
  end if;
  if (select count(*) from public.calm_reels_v1_slot_attempts where run_id=rid)<>2 then
    raise exception 'Attempt ledger mismatch';
  end if;
end;
$test$;
