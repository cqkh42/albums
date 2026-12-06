-- Hand-written in place of drizzle-kit's table rebuild, which would trip the foreign keys from
-- ratings and album_lists on D1. The CHECK matches the table-level check in src/schema.ts.
ALTER TABLE `albums` ADD `duration_ms` integer CONSTRAINT "albums_duration_ms" CHECK("duration_ms" IS NULL OR "duration_ms" > 0);
