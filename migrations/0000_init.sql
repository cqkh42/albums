CREATE TABLE `album_lists` (
	`album_id` integer NOT NULL,
	`list_id` integer NOT NULL,
	`external_id` text,
	`url` text,
	`votes` integer,
	`average_rating` real,
	`controversial_score` real,
	PRIMARY KEY(`album_id`, `list_id`),
	FOREIGN KEY (`album_id`) REFERENCES `albums`(`id`) ON UPDATE no action ON DELETE cascade,
	FOREIGN KEY (`list_id`) REFERENCES `lists`(`id`) ON UPDATE no action ON DELETE cascade,
	CONSTRAINT "album_lists_votes_nonneg" CHECK("album_lists"."votes" IS NULL OR "album_lists"."votes" >= 0),
	CONSTRAINT "album_lists_average_rating_range" CHECK("album_lists"."average_rating" IS NULL OR "album_lists"."average_rating" BETWEEN 0 AND 5)
);
--> statement-breakpoint
CREATE INDEX `album_lists_list_id_idx` ON `album_lists` (`list_id`);--> statement-breakpoint
CREATE UNIQUE INDEX `album_lists_external_id_unique` ON `album_lists` (`list_id`,`external_id`);--> statement-breakpoint
CREATE TABLE `albums` (
	`id` integer PRIMARY KEY AUTOINCREMENT NOT NULL,
	`spotify_id` text,
	`title` text NOT NULL,
	`artist` text NOT NULL,
	`year` integer,
	`genres` text DEFAULT '[]' NOT NULL,
	`styles` text DEFAULT '[]' NOT NULL,
	`covers` text DEFAULT '[]' NOT NULL,
	CONSTRAINT "albums_title_not_blank" CHECK(length(trim("albums"."title")) > 0),
	CONSTRAINT "albums_artist_not_blank" CHECK(length(trim("albums"."artist")) > 0),
	CONSTRAINT "albums_year_range" CHECK("albums"."year" IS NULL OR "albums"."year" BETWEEN 1900 AND 2100),
	CONSTRAINT "albums_genres_json" CHECK(json_valid("albums"."genres") AND json_type("albums"."genres") = 'array'),
	CONSTRAINT "albums_styles_json" CHECK(json_valid("albums"."styles") AND json_type("albums"."styles") = 'array'),
	CONSTRAINT "albums_covers_json" CHECK(json_valid("albums"."covers") AND json_type("albums"."covers") = 'array')
);
--> statement-breakpoint
CREATE UNIQUE INDEX `albums_spotify_id_unique` ON `albums` (`spotify_id`);--> statement-breakpoint
CREATE TABLE `lists` (
	`id` integer PRIMARY KEY AUTOINCREMENT NOT NULL,
	`slug` text NOT NULL,
	`name` text NOT NULL,
	`url` text,
	CONSTRAINT "lists_slug_format" CHECK("lists"."slug" GLOB '[a-z0-9]*' AND "lists"."slug" NOT GLOB '*[^a-z0-9-]*')
);
--> statement-breakpoint
CREATE UNIQUE INDEX `lists_slug_unique` ON `lists` (`slug`);--> statement-breakpoint
CREATE TABLE `ratings` (
	`album_id` integer PRIMARY KEY NOT NULL,
	`rating` integer NOT NULL,
	`favourite` integer DEFAULT false NOT NULL,
	`rated_at` text DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')) NOT NULL,
	FOREIGN KEY (`album_id`) REFERENCES `albums`(`id`) ON UPDATE no action ON DELETE cascade,
	CONSTRAINT "ratings_rating_range" CHECK("ratings"."rating" BETWEEN 1 AND 5),
	CONSTRAINT "ratings_favourite_bool" CHECK("ratings"."favourite" IN (0, 1)),
	CONSTRAINT "ratings_rated_at_iso" CHECK("ratings"."rated_at" GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T*Z')
);
