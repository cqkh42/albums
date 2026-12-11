ALTER TABLE `album_lists` ADD `year` integer;--> statement-breakpoint
ALTER TABLE `album_lists` ADD `winner` integer DEFAULT false NOT NULL;--> statement-breakpoint
INSERT INTO `lists` (`slug`, `name`, `url`) VALUES ('mercury', 'Mercury Prize', 'https://www.mercuryprize.com');
