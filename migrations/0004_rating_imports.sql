CREATE TABLE `rating_imports` (
	`album_id` integer PRIMARY KEY NOT NULL,
	`imported_at` text DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')) NOT NULL,
	FOREIGN KEY (`album_id`) REFERENCES `albums`(`id`) ON UPDATE no action ON DELETE cascade
);
--> statement-breakpoint
-- Rebuild ratings to change its foreign key to ON DELETE RESTRICT. ratings is a child table, so dropping it
-- cascades nothing; deferring the foreign keys lets the copy run inside D1's migration transaction.
PRAGMA defer_foreign_keys = true;--> statement-breakpoint
CREATE TABLE `__new_ratings` (
	`album_id` integer PRIMARY KEY NOT NULL,
	`rating` integer NOT NULL,
	`favourite` integer DEFAULT false NOT NULL,
	`rated_at` text DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')) NOT NULL,
	FOREIGN KEY (`album_id`) REFERENCES `albums`(`id`) ON UPDATE no action ON DELETE restrict,
	CONSTRAINT "ratings_rating_range" CHECK("__new_ratings"."rating" BETWEEN 1 AND 5),
	CONSTRAINT "ratings_favourite_bool" CHECK("__new_ratings"."favourite" IN (0, 1)),
	CONSTRAINT "ratings_rated_at_iso" CHECK("__new_ratings"."rated_at" GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T*Z')
);
--> statement-breakpoint
INSERT INTO `__new_ratings`("album_id", "rating", "favourite", "rated_at") SELECT "album_id", "rating", "favourite", "rated_at" FROM `ratings`;--> statement-breakpoint
DROP TABLE `ratings`;--> statement-breakpoint
ALTER TABLE `__new_ratings` RENAME TO `ratings`;--> statement-breakpoint
PRAGMA defer_foreign_keys = false;--> statement-breakpoint
-- Every album rated now counts as imported: from here on the sync copies a 1001 rating in once, never again.
INSERT INTO `rating_imports` (`album_id`) SELECT `album_id` FROM `ratings`;--> statement-breakpoint
-- Apple Music links are no longer collected or served. The column stays: dropping it would mean rebuilding albums.
UPDATE `albums` SET `apple_music_url` = NULL;