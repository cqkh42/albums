import type { Page } from '@playwright/test';
import { card, expect, test, tiles } from './api';

const star = (page: Page, n: number) => card(page).getByRole('radio', { name: `${n} star` });
const badge = (page: Page, nth: number) => page.locator('#grid > li').nth(nth).locator('.badge');
// Album 020 (id 20) starts unrated.
const open20 = async (page: Page) => {
  await page.goto('/?sort=name#album/20');
  await expect(star(page, 4)).toBeVisible();
};

test('saves a rating and a favourite', async ({ page, api }) => {
  await open20(page);
  await star(page, 4).click();
  await expect(card(page).getByText('Saved')).toBeVisible();
  await card(page).getByRole('button', { name: 'Favourite' }).click();
  await expect.poll(() => api.writes).toEqual(['PUT 20 {"rating":4}', 'PUT 20 {"favourite":true}']);
  await expect(badge(page, 19)).toContainText('Rated 4 of 5, a favourite');
});

test('clears a rating, after asking', async ({ page, api }) => {
  await page.goto('/?sort=name#album/2');
  await card(page).getByRole('button', { name: 'Clear rating' }).click();
  await card(page).getByRole('button', { name: 'Yes' }).click();
  await expect.poll(() => api.writes).toEqual(['DELETE 2']);
  await expect(badge(page, 1)).toHaveCount(0);
});

test('sends one save at a time, then only the latest change', async ({ page, api }) => {
  api.hold();
  await open20(page);
  await star(page, 1).click();
  await star(page, 2).click();
  await star(page, 5).click();
  await expect.poll(() => api.writes).toEqual(['PUT 20 {"rating":1}']);
  api.release();
  await expect(card(page).getByText('Saved')).toBeVisible();
  expect(api.writes).toEqual(['PUT 20 {"rating":1}', 'PUT 20 {"rating":5}']);
  await expect(star(page, 5)).toBeChecked();
});

test('a failed save says so and goes back to what the server has', async ({ page, api }) => {
  api.writeStatus = 500;
  await page.goto('/?sort=name#album/2'); // rated 4
  await star(page, 1).click();
  await expect(card(page).getByText("Couldn't save. The database is away.")).toBeVisible();
  await expect(star(page, 4)).toBeChecked();
  await page.keyboard.press('Escape');
  await expect(card(page)).toBeHidden();
  await expect(page.getByRole('alert')).toBeEmpty(); // it was seen in the card
});

test('a save that fails after the card is closed still says so', async ({ page, api }) => {
  api.hold();
  api.writeStatus = 500;
  await open20(page);
  await star(page, 4).click();
  await page.keyboard.press('Escape');
  await expect(badge(page, 19)).toContainText('Rated 4 of 5');
  api.release();
  const alert = page.getByRole('alert');
  await expect(alert).toContainText("Couldn't save your change to Album 020. The database is away.");
  await expect(badge(page, 19)).toHaveCount(0);
  await alert.getByRole('button', { name: 'Dismiss' }).click();
  await expect(alert).toBeEmpty();
});

test('a save that fails while another album is open names the one it was for', async ({ page, api }) => {
  api.hold();
  api.writeStatus = 500;
  await open20(page);
  await star(page, 4).click();
  await card(page).focus();
  await page.keyboard.press('ArrowRight');
  await expect(card(page).getByRole('heading')).toHaveText('Album 021');
  api.release();
  await expect(card(page).getByText("Couldn't save your change to Album 020.")).toBeVisible();
});

test('an expired sign-in offers the way back in', async ({ page, api }) => {
  api.writeStatus = 401;
  await open20(page);
  await star(page, 4).click();
  await expect(card(page).getByText('Your sign-in has expired.')).toBeVisible();
  await expect(card(page).getByRole('link', { name: 'Sign in' })).toHaveAttribute('href', /^\/login\?to=%2F%3Fsort%3Dname%23album%2F20/);
});

test('rating an album takes it out of "Not rated"', async ({ page }) => {
  await page.goto('/?sort=name&show=unrated');
  await expect(tiles(page)).toHaveCount(290);
  await tiles(page).first().click();
  await star(page, 3).click();
  await expect(tiles(page)).toHaveCount(289);
});

test('counts every album that failed', async ({ page, api }) => {
  api.hold();
  api.writeStatus = 500;
  await page.goto('/?sort=name');
  for (const n of [20, 21, 22, 23]) {
    await tiles(page).nth(n - 1).click();
    await card(page).getByRole('button', { name: 'Favourite' }).click();
    await page.keyboard.press('Escape');
    await expect(card(page)).toBeHidden();
  }
  api.release();
  const alert = page.getByRole('alert');
  await expect(alert).toContainText("Couldn't save your changes to Album 020, Album 021 and 2 more. The database is away.");
  // Dismissing it from the keyboard leaves focus in the grid, not lost.
  await alert.getByRole('button', { name: 'Dismiss' }).press('Enter');
  await expect(alert).toBeEmpty();
  await expect(tiles(page).nth(22)).toBeFocused();
});

test('trying again clears the failure', async ({ page, api }) => {
  api.writeStatus = 500;
  await open20(page);
  await star(page, 4).click();
  await expect(card(page).getByText("Couldn't save.")).toBeVisible();
  api.writeStatus = 200;
  await star(page, 4).click();
  await expect(card(page).getByText('Saved')).toBeVisible();
  await expect(card(page).getByText("Couldn't save.")).toHaveCount(0);
});

test("one album's failure is not hidden by another's save", async ({ page, api }) => {
  api.hold();
  api.writeStatus = 500;
  await open20(page);
  await star(page, 4).click();
  await card(page).focus();
  await page.keyboard.press('ArrowRight');
  api.release();
  const failed = card(page).getByText("Couldn't save your change to Album 020.");
  await expect(failed).toBeVisible();
  api.writeStatus = 200;
  await star(page, 2).click();
  await expect(card(page).getByText('Saved')).toBeVisible();
  await expect(failed).toBeVisible();
});
