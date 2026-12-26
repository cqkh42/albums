import { card, expect, test, tiles } from './api';

test('sorts, flips and finishes adding every tile', async ({ page }) => {
  await page.goto('/');
  await page.locator('#sort').selectOption('name');
  await expect(tiles(page).first()).toHaveAttribute('title', /^Album 001 /);
  await expect(tiles(page)).toHaveCount(300);
  await page.getByRole('button', { name: 'Z–A' }).click();
  await expect(tiles(page).first()).toHaveAttribute('title', /^Album 300 /);
  await expect(tiles(page)).toHaveCount(300);
  await expect(tiles(page).last()).toHaveAttribute('title', /^Album 001 /);
  expect(page.url()).toContain('?sort=name&order=desc');
});

test('a search made while tiles are still being added covers them all', async ({ page }) => {
  await page.goto('/?sort=name');
  await tiles(page).first().waitFor();
  const found = await page.evaluate(() => {
    const set = (sel: string, value: string, type: string) => {
      const field = document.querySelector(sel) as HTMLInputElement;
      field.value = value;
      field.dispatchEvent(new Event(type));
    };
    set('#sort', 'year', 'change');
    const before = document.querySelectorAll('#grid > li').length;
    set('#q', 'album 300', 'input');
    return [before < 300, document.querySelectorAll('#grid > li').length];
  });
  expect(found).toEqual([true, 300]);
  await expect(tiles(page)).toHaveCount(1);
});

test('filters, and divides rated from unrated', async ({ page }) => {
  await page.goto('/?sort=rating');
  await expect(page.locator('.divider')).toHaveText('Not rated yet · 290');
  await expect(tiles(page).first()).toHaveAttribute('title', /^Album 001 /);
  await page.locator('#filter').selectOption('rated');
  await expect(tiles(page)).toHaveCount(10);
  await expect(page.locator('.divider')).toHaveCount(0);
});

test('opens to the view in the URL', async ({ page }) => {
  await page.goto('/?sort=name&order=desc&show=rated&q=album');
  await expect(tiles(page)).toHaveCount(10);
  await expect(tiles(page).first()).toHaveAttribute('title', /^Album 010 /);
  await expect(page.locator('#q')).toHaveValue('album');
});

test('says when nothing matches', async ({ page }) => {
  await page.goto('/?q=nothing+like+this');
  await expect(page.getByText('No matches')).toBeVisible();
});

test('moves between tiles with the keyboard', async ({ page }) => {
  await page.goto('/?sort=name');
  await tiles(page).first().focus();
  await page.keyboard.press('ArrowRight');
  await expect(tiles(page).nth(1)).toBeFocused();
  await page.keyboard.press('End');
  await expect(tiles(page).last()).toBeFocused();
  await page.keyboard.press('Home');
  await expect(tiles(page).first()).toBeFocused();
});

test('opens the card from a tile, steps through albums, and closes with Back', async ({ page }) => {
  await page.goto('/?sort=name');
  await tiles(page).first().click();
  await expect(card(page).getByRole('heading')).toHaveText('Album 001');
  expect(page.url()).toContain('?sort=name#album/1-album-001');
  await page.keyboard.press('ArrowRight');
  await expect(card(page).getByRole('heading')).toHaveText('Album 002');
  await page.goBack();
  await expect(card(page)).toBeHidden();
  await expect(tiles(page).nth(1)).toBeFocused();
});

test('opens the card a link points at', async ({ page }) => {
  await page.goto('/#album/42-an-old-title');
  await expect(card(page).getByRole('heading')).toHaveText('Album 042');
  await page.keyboard.press('Escape');
  await expect(card(page)).toBeHidden();
  await expect.poll(() => new URL(page.url()).hash).toBe('');
});

test('offers another go when the albums cannot be loaded', async ({ page, api }) => {
  api.readStatus = 500;
  await page.goto('/');
  const again = page.getByRole('button', { name: 'Try again' });
  await expect(again).toBeVisible();
  api.readStatus = 200;
  await again.click();
  await expect(tiles(page)).toHaveCount(300);
});

test('picks up ratings made elsewhere when the app is reopened', async ({ page, api }) => {
  await page.clock.install();
  await page.goto('/?sort=name');
  await expect(tiles(page).first()).toBeVisible();
  api.albums[1].rating = 1;
  api.albums[1].ratedAt = '2026-05-05T00:00:00.000Z';
  await page.clock.fastForward(120_000);
  await page.evaluate(() => document.dispatchEvent(new Event('visibilitychange')));
  await expect(page.locator('#grid > li').nth(1).locator('.badge')).toContainText('Rated 1 of 5');
});
