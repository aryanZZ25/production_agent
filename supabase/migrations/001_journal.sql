begin;
create schema pluto;
revoke all on schema pluto from public, anon;
grant usage on schema pluto to authenticated;

create table pluto.reflections (
    id bigint generated always as identity primary key,
    user_id uuid not null default auth.uid() references auth.users(id) on delete cascade,
    date text not null, responses text not null, summary text not null,
    wins text not null, challenges text not null, focus text not null,
    created_at text not null, submission_id text,
    unique (user_id, id), unique (user_id, submission_id)
);
create index reflections_order on pluto.reflections(user_id, date desc, created_at desc, id desc);
create table pluto.commitments (
    id bigint generated always as identity primary key,
    user_id uuid not null default auth.uid() references auth.users(id) on delete cascade,
    reflection_id bigint, text text not null, normalized_key text not null,
    source text not null default 'user_commitment', status text not null default 'pending',
    postponed_count integer not null default 0, note text not null default '',
    created_at text not null, updated_at text not null,
    foreign key (user_id, reflection_id) references pluto.reflections(user_id,id)
        on delete set null (reflection_id)
);
create index commitments_owner on pluto.commitments(user_id, reflection_id);
create table pluto.memory_items (
    id bigint generated always as identity primary key,
    user_id uuid not null default auth.uid() references auth.users(id) on delete cascade,
    kind text not null, content text not null, normalized_key text not null,
    source text not null default 'confirmed_fact', mention_count integer not null default 1,
    first_seen text not null, last_seen text not null, active integer not null default 1,
    unique (user_id, id), unique (user_id, kind, normalized_key)
);
create table pluto.reflection_memory_links (
    id bigint generated always as identity primary key,
    user_id uuid not null default auth.uid() references auth.users(id) on delete cascade,
    reflection_id bigint not null, memory_item_id bigint not null, created_at text not null,
    unique (reflection_id, memory_item_id),
    foreign key (user_id, reflection_id) references pluto.reflections(user_id,id) on delete cascade,
    foreign key (user_id, memory_item_id) references pluto.memory_items(user_id,id) on delete cascade
);
create index memory_links_owner on pluto.reflection_memory_links(user_id, reflection_id);
create index memory_links_item on pluto.reflection_memory_links(user_id, memory_item_id);
do $$
declare t text;
begin
    foreach t in array array['reflections','commitments','memory_items','reflection_memory_links'] loop
        execute format('alter table pluto.%I enable row level security', t);
        execute format('create policy own_rows on pluto.%I for all to authenticated
            using (user_id = (select auth.uid())) with check (user_id = (select auth.uid()))', t);
        execute format('grant select, insert, update, delete on pluto.%I to authenticated', t);
    end loop;
end $$;
grant usage on all sequences in schema pluto to authenticated;
commit;
