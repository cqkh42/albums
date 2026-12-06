import { createInsertSchema } from 'drizzle-zod';
import { z } from 'zod';
import { ratings } from './schema';

const ratingInsert = createInsertSchema(ratings);

/**
 * Body of PUT /api/ratings/:albumId, generated from the ratings table (so an integer rating and a
 * boolean favourite) and tightened to match its CHECK: whole stars from 1 to 5.
 */
export const ratingBody = ratingInsert
  .pick({ rating: true, favourite: true })
  .extend({ rating: ratingInsert.shape.rating.min(1).max(5) })
  .strict();

export const albumIdParam = z.object({ albumId: z.coerce.number().int().positive() });

export const listQuery = z.object({ list: z.string().regex(/^[a-z0-9-]+$/).optional() });
