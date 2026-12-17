-- 자재창고 웹앱: anon/authenticated 역할 테이블 권한 부여
-- schema.sql 실행 후 public 테이블에 anon 권한이 없어 401(permission denied)이 나면 이 파일을 Supabase SQL Editor에서 실행하세요.
-- 여러 번 실행해도 안전합니다.

grant usage on schema public to anon, authenticated;
grant select, insert, update, delete on public.zones to anon, authenticated;
grant select, insert, update, delete on public.items to anon, authenticated;
grant select, insert, update, delete on public.stock_logs to anon, authenticated;
