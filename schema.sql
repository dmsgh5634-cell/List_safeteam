-- 자재창고 리스트 웹앱 Supabase 스키마 (PostgreSQL + Storage)
-- Supabase SQL Editor에 그대로 붙여넣어 실행하세요.

-- 1. 구역 테이블
create table if not exists public.zones (
  id text primary key,              -- 'A', 'B', 'C', 'D', 'E', 'F', 'G', 'HOSE', 'EQUIP', 'EXT'
  name text not null,               -- 'A구역', '호스 보관' 등
  sort_order int not null default 0,
  updated_at timestamptz not null default now()
);

-- 기본 구역 데이터 (도면 기준)
insert into public.zones (id, name, sort_order) values
  ('A', 'A구역', 1),
  ('B', 'B구역', 2),
  ('C', 'C구역', 3),
  ('D', 'D구역', 4),
  ('E', 'E구역', 5),
  ('F', 'F구역', 6),
  ('G', 'G구역', 7),
  ('HOSE', '호스 보관', 8),
  ('EQUIP', '장비실', 9),
  ('EXT', '소화기 수리 보관', 10)
on conflict (id) do nothing;

-- 2. 자재 품목 테이블
create table if not exists public.items (
  id uuid primary key default gen_random_uuid(),
  zone_id text not null references public.zones(id) on delete cascade,
  name text not null,               -- 품명
  spec text default '',             -- 규격/메모
  quantity int not null default 0 check (quantity >= 0),
  unit text not null default '개',  -- 단위 (개, 박스, 롤 등)
  photo_url text default '',        -- Supabase Storage 공개 URL
  updated_at timestamptz not null default now(),
  updated_by text default '현장'
);

create index if not exists idx_items_zone_id on public.items(zone_id);
create index if not exists idx_items_name on public.items(name);

-- 3. 입출고 기록 테이블
create table if not exists public.stock_logs (
  id uuid primary key default gen_random_uuid(),
  item_id uuid references public.items(id) on delete set null,
  zone_id text not null,
  item_name text not null,
  delta int not null,               -- +1, -1, 신규등록 등
  after_qty int not null,
  actor text default '현장',
  created_at timestamptz not null default now()
);

create index if not exists idx_stock_logs_created_at on public.stock_logs(created_at desc);

-- 4. RLS (현장 QR 스캔 무로그인 사용 기준 공개 정책; 필요 시 인증 추가)
alter table public.zones enable row level security;
alter table public.items enable row level security;
alter table public.stock_logs enable row level security;

drop policy if exists "zones_all" on public.zones;
create policy "zones_all" on public.zones for all using (true) with check (true);

drop policy if exists "items_all" on public.items;
create policy "items_all" on public.items for all using (true) with check (true);

drop policy if exists "stock_logs_all" on public.stock_logs;
create policy "stock_logs_all" on public.stock_logs for all using (true) with check (true);

-- 5. 사진 저장용 Storage 버킷 ('item-photos')
insert into storage.buckets (id, name, public)
values ('item-photos', 'item-photos', true)
on conflict (id) do nothing;

drop policy if exists "item_photos_read" on storage.objects;
create policy "item_photos_read" on storage.objects for select using (bucket_id = 'item-photos');

drop policy if exists "item_photos_insert" on storage.objects;
create policy "item_photos_insert" on storage.objects for insert with check (bucket_id = 'item-photos');

drop policy if exists "item_photos_update" on storage.objects;
create policy "item_photos_update" on storage.objects for update using (bucket_id = 'item-photos');

drop policy if exists "item_photos_delete" on storage.objects;
create policy "item_photos_delete" on storage.objects for delete using (bucket_id = 'item-photos');
