-- Hand-written in place of drizzle-kit's table rebuild: dropping and recreating albums would trip
-- the foreign keys from ratings and album_lists on D1. ADD COLUMN keeps every row and constraint;
-- the CHECKs match the table-level checks in src/schema.ts.
ALTER TABLE `albums` ADD `wikipedia_url` text CONSTRAINT "albums_wikipedia_url" CHECK("wikipedia_url" IS NULL OR "wikipedia_url" LIKE 'https://%.wikipedia.org/wiki/%');--> statement-breakpoint
ALTER TABLE `albums` ADD `apple_music_url` text CONSTRAINT "albums_apple_music_url" CHECK("apple_music_url" IS NULL OR "apple_music_url" LIKE 'https://music.apple.com/%');
