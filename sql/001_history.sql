-- ちょこまな しゃかい・れきし（source_app = 'history'）
-- 地理（cm_geography_*）と同じ仕組みで、起動チケットの確認・学習記録とメダルの保存・教材一覧の登録・
-- 画面と通信のログ保存を行う。何度実行しても同じ結果になる。

create table if not exists public.cm_history_devices (
  device_hash text primary key check (device_hash ~ '^[a-f0-9]{64}$'),
  profile_id uuid not null,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);

create table if not exists public.cm_history_launches (
  ticket_hash text primary key,
  device_hash text not null references public.cm_history_devices(device_hash),
  profile_id uuid not null,
  plan_item_id uuid,
  menu_id text,
  content_version text,
  claimed_at timestamptz not null default now()
);

create table if not exists public.cm_history_saved_attempts (
  attempt_id uuid primary key,
  profile_id uuid not null,
  fingerprint text not null,
  saved_at timestamptz not null default now()
);

-- 画面操作・通信・音声などの記録（UI/UXと速度の改善用）。学習記録とは分けて置く。
create table if not exists public.cm_history_client_logs (
  log_id bigint generated always as identity primary key,
  profile_id uuid not null,
  device_hash text not null,
  build text,
  rows jsonb not null check (jsonb_typeof(rows) = 'array'),
  received_at timestamptz not null default now()
);
create index if not exists cm_history_client_logs_profile_idx
  on public.cm_history_client_logs (profile_id, received_at desc);

alter table public.cm_history_devices enable row level security;
alter table public.cm_history_launches enable row level security;
alter table public.cm_history_saved_attempts enable row level security;
alter table public.cm_history_client_logs enable row level security;
revoke all on public.cm_history_devices, public.cm_history_launches,
  public.cm_history_saved_attempts, public.cm_history_client_logs from anon, authenticated;

create or replace function public.cm_history_claim_v1(p_device_hash text, p_ticket_hash text)
returns jsonb language plpgsql set search_path to '' as $function$
declare t public.chokomana_launch_tickets; l public.cm_history_launches; owner uuid;
begin
  if p_device_hash !~ '^[a-f0-9]{64}$' then raise exception 'invalid device'; end if;
  if p_ticket_hash is null then
    select profile_id into owner from public.cm_history_devices where device_hash = p_device_hash;
    return jsonb_build_object('profile_id', owner);
  end if;
  if p_ticket_hash !~ '^[a-f0-9]{64}$' then raise exception 'invalid ticket'; end if;
  update public.chokomana_launch_tickets set used_at = now()
  where ticket_hash = p_ticket_hash and source_app = 'history'
    and expires_at > now() and used_at is null returning * into t;
  if found then
    insert into public.cm_history_devices(device_hash, profile_id) values (p_device_hash, t.profile_id::uuid)
      on conflict (device_hash) do update set profile_id = excluded.profile_id, updated_at = now();
    insert into public.cm_history_launches(ticket_hash, device_hash, profile_id, plan_item_id, menu_id, content_version)
      values (p_ticket_hash, p_device_hash, t.profile_id::uuid, t.plan_item_id::uuid, t.menu_id, t.content_version)
      returning * into l;
  else
    -- 応答が届かなかったときは、同じブラウザーがリンクの有効期限内にやり直せる。
    select x.* into l from public.cm_history_launches x
      join public.cm_history_devices d using (device_hash)
      join public.chokomana_launch_tickets q on q.ticket_hash = x.ticket_hash
      where x.ticket_hash = p_ticket_hash and x.device_hash = p_device_hash
        and x.profile_id = d.profile_id and q.expires_at > now();
    if not found then return '{}'::jsonb; end if;
  end if;
  return jsonb_build_object('profile_id', l.profile_id, 'assignment',
    case when l.plan_item_id is not null then jsonb_build_object(
      'plan_item_id', l.plan_item_id, 'menu_id', l.menu_id, 'content_version', l.content_version) end);
end $function$;

create or replace function public.cm_history_save_v1(p_device_hash text, p_profile uuid, p_events jsonb, p_medal jsonb)
returns jsonb language plpgsql security definer set search_path to '' as $function$
declare v jsonb; e public.chokomana_learning_events; a uuid; sig text; old record;
  fault_code text; fault_column text; fault_constraint text;
begin
  perform 1 from public.cm_history_devices where device_hash = p_device_hash and profile_id = p_profile for share;
  if not found then raise exception 'unverified profile' using errcode = '42501'; end if;
  if jsonb_typeof(p_events) is distinct from 'array' or jsonb_array_length(p_events) not between 2 and 2000
     or pg_column_size(p_events) > 4000000 then raise exception 'invalid event batch'; end if;
  a := (p_events->0->>'attempt_id')::uuid;
  sig := md5(jsonb_build_array(p_events, p_medal)::text);
  insert into public.cm_history_saved_attempts values (a, p_profile, sig, now())
    on conflict (attempt_id) do nothing;
  if not found then
    select profile_id, fingerprint into old from public.cm_history_saved_attempts where attempt_id = a;
    if old.profile_id is distinct from p_profile or old.fingerprint is distinct from sig then
      raise exception 'attempt content conflict' using errcode = '23505';
    end if;
    return jsonb_build_object('attempt_id', a);
  end if;
  for v in select value from jsonb_array_elements(p_events) loop
    if v->>'source_app' is distinct from 'history' or (v->>'attempt_id')::uuid is distinct from a
      or (v->>'profile_id')::uuid is distinct from p_profile
      or coalesce(v->>'event_hash', '') !~ '^[a-f0-9]{64}$' then raise exception 'event mismatch';
    end if;
    begin
      e := jsonb_populate_record(null::public.chokomana_learning_events, v);
      insert into public.chokomana_learning_events (
        event_id, profile_id, source_app, attempt_id, app_version, content_version,
        event_type, occurred_at, payload, schema_version, sequence, question_id,
        occurrence_id, segment_id, event_hash, received_at
      ) values (
        e.event_id, e.profile_id, e.source_app, e.attempt_id, e.app_version, e.content_version,
        e.event_type, e.occurred_at, e.payload, e.schema_version, e.sequence, e.question_id,
        e.occurrence_id, coalesce(e.segment_id, a), e.event_hash, now()
      );
    exception when others then
      get stacked diagnostics fault_code = returned_sqlstate, fault_column = column_name,
        fault_constraint = constraint_name;
      raise exception using errcode = fault_code, message = 'history event write failed',
        detail = jsonb_build_object('column', fault_column, 'constraint', fault_constraint)::text;
    end;
  end loop;
  if p_medal is not null and p_medal <> 'null'::jsonb then
    if p_medal->>'source_app' is distinct from 'history'
      or (p_medal->>'profile_id')::uuid is distinct from p_profile
      or (p_medal->>'attempt_id')::uuid is distinct from a then raise exception 'medal mismatch'; end if;
    begin
      insert into public.chokomana_stamps
      (profile_id, source_app, attempt_id, category_key, category_label, stamp_char, reading,
       difficulty, correct_count, total_count, grade, finished_at)
      select s.profile_id, s.source_app, s.attempt_id, s.category_key, s.category_label, s.stamp_char, s.reading,
       s.difficulty, s.correct_count, s.total_count, s.grade, s.finished_at
      from jsonb_populate_record(null::public.chokomana_stamps, p_medal) s;
    exception when others then
      get stacked diagnostics fault_code = returned_sqlstate, fault_column = column_name,
        fault_constraint = constraint_name;
      raise exception using errcode = fault_code, message = 'history medal write failed',
        detail = jsonb_build_object('column', fault_column, 'constraint', fault_constraint)::text;
    end;
  end if;
  return jsonb_build_object('attempt_id', a);
end $function$;

create or replace function public.cm_history_publish_catalog_v1(p_rows jsonb)
returns jsonb language plpgsql security definer set search_path to '' as $function$
declare row_count integer;
begin
  if jsonb_typeof(p_rows) is distinct from 'array' or jsonb_array_length(p_rows) not between 1 and 200
      or pg_column_size(p_rows) > 1000000 then
    raise exception 'invalid history catalog batch' using errcode = '22023';
  end if;
  if exists (select 1 from jsonb_array_elements(p_rows) r
       where r->>'source_app' is distinct from 'history'
         or coalesce(r->>'entry_id','') !~ '^history[.][a-zA-Z0-9._-]+$'
         or coalesce(r->>'content_version','') !~ '^history-[a-zA-Z0-9._-]+$'
         or coalesce(r->>'entry_type','') not in ('menu','question','skill')
         or jsonb_typeof(r->'payload') is distinct from 'object'
         or r->>'schema_version' is distinct from '1') then
    raise exception 'invalid history catalog row' using errcode = '22023';
  end if;
  insert into public.chokomana_learning_catalog (schema_version, source_app, entry_type, entry_id, content_version, payload)
  select c.schema_version,c.source_app,c.entry_type,c.entry_id,c.content_version,c.payload
  from jsonb_populate_recordset(null::public.chokomana_learning_catalog,p_rows) c
  on conflict (source_app,entry_type,entry_id,content_version) do update
  set payload = excluded.payload
  where public.chokomana_learning_catalog.payload is distinct from excluded.payload;
  get diagnostics row_count = row_count;
  return jsonb_build_object('received',jsonb_array_length(p_rows),'changed',row_count);
end $function$;

create or replace function public.cm_history_log_v1(p_device_hash text, p_profile uuid, p_build text, p_rows jsonb)
returns jsonb language plpgsql security definer set search_path to '' as $function$
begin
  perform 1 from public.cm_history_devices where device_hash = p_device_hash and profile_id = p_profile;
  if not found then raise exception 'unverified profile' using errcode = '42501'; end if;
  if jsonb_typeof(p_rows) is distinct from 'array' or jsonb_array_length(p_rows) not between 1 and 300
     or pg_column_size(p_rows) > 300000 then raise exception 'invalid log batch' using errcode = '22023'; end if;
  insert into public.cm_history_client_logs(profile_id, device_hash, build, rows)
  values (p_profile, p_device_hash, left(coalesce(p_build, ''), 40), p_rows);
  -- 端末ごとの記録は直近60日分だけ残す。
  delete from public.cm_history_client_logs
   where device_hash = p_device_hash and received_at < now() - interval '60 days';
  return jsonb_build_object('received', jsonb_array_length(p_rows));
end $function$;

revoke all on function public.cm_history_claim_v1(text, text) from public, anon, authenticated;
revoke all on function public.cm_history_save_v1(text, uuid, jsonb, jsonb) from public, anon, authenticated;
revoke all on function public.cm_history_publish_catalog_v1(jsonb) from public, anon, authenticated;
revoke all on function public.cm_history_log_v1(text, uuid, text, jsonb) from public, anon, authenticated;
grant execute on function public.cm_history_claim_v1(text, text) to service_role;
grant execute on function public.cm_history_save_v1(text, uuid, jsonb, jsonb) to service_role;
grant execute on function public.cm_history_publish_catalog_v1(jsonb) to service_role;
grant execute on function public.cm_history_log_v1(text, uuid, text, jsonb) to service_role;
