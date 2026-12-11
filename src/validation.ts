import { z } from 'zod';

/**
 * Body of PUT /api/admin/ratings/:albumId. Whole stars from 1 to 5 (matching the ratings CHECK) and/or the
 * favourite flag; at least one. Each can be sent without the other, on a rated album or not.
 */
export const ratingBody = z
  .strictObject({
    rating: z.int().min(1).max(5).optional(),
    favourite: z.boolean().optional(),
  })
  .refine((b) => b.rating !== undefined || b.favourite !== undefined, { message: 'Send rating, favourite, or both' });

/** A positive integer id written plainly: no exponents, hex, signs, spaces or leading zeros. */
export const albumIdParam = z.object({
  albumId: z
    .string()
    .regex(/^[1-9]\d{0,14}$/)
    .transform(Number),
});

export const listQuery = z.object({ list: z.string().regex(/^[a-z0-9-]{1,64}$/).optional() });
