-- Rebuild ratings so an album can be a favourite without stars: rating and rated_at become nullable.
-- ratings is a child table, so dropping it cascades nothing; deferring the foreign keys lets the copy run
-- inside D1's migration transaction.
PRAGMA defer_foreign_keys = true;--> statement-breakpoint
CREATE TABLE `__new_ratings` (
	`album_id` integer PRIMARY KEY NOT NULL,
	`rating` integer,
	`favourite` integer DEFAULT false NOT NULL,
	`rated_at` text,
	FOREIGN KEY (`album_id`) REFERENCES `albums`(`id`) ON UPDATE no action ON DELETE restrict,
	CONSTRAINT "ratings_rating_range" CHECK("__new_ratings"."rating" IS NULL OR "__new_ratings"."rating" BETWEEN 1 AND 5),
	CONSTRAINT "ratings_favourite_bool" CHECK("__new_ratings"."favourite" IN (0, 1)),
	CONSTRAINT "ratings_rated_at_iso" CHECK("__new_ratings"."rated_at" IS NULL OR "__new_ratings"."rated_at" GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T*Z'),
	CONSTRAINT "ratings_rated_at_with_rating" CHECK(("__new_ratings"."rating" IS NULL) = ("__new_ratings"."rated_at" IS NULL)),
	CONSTRAINT "ratings_not_empty" CHECK("__new_ratings"."rating" IS NOT NULL OR "__new_ratings"."favourite" = 1)
);
--> statement-breakpoint
INSERT INTO `__new_ratings`("album_id", "rating", "favourite", "rated_at") SELECT "album_id", "rating", "favourite", "rated_at" FROM `ratings`;--> statement-breakpoint
DROP TABLE `ratings`;--> statement-breakpoint
ALTER TABLE `__new_ratings` RENAME TO `ratings`;--> statement-breakpoint
PRAGMA defer_foreign_keys = false;