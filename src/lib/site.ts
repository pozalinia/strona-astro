import { getCollection, type CollectionEntry } from 'astro:content';

export type Post = CollectionEntry<'posts'>;
export type Page = CollectionEntry<'pages'>;
export type Tag = CollectionEntry<'tags'>;
export type Author = CollectionEntry<'authors'>;

export const SITE = {
  name: 'POZa Linią',
  logo: { src: '/media/website/logo_light.png', width: 500, height: 500 },
  favicon: '/media/website/favicon.ico',
  /** Publii: „Tags posts per page” */
  tagPostsPerPage: 5,
};

export const postUrl = (slug: string) => `/post/${slug}/`;
export const tagUrl = (slug: string) => `/post/tags/${slug}/`;
export const authorUrl = (slug: string) => `/post/authors/${slug}/`;
export const pageUrl = (page: Page) => `/${page.data.parent ? `${page.data.parent}/` : ''}${page.id}/`;

/** Wpis ukryty ma własną stronę, ale nie pojawia się na listach (tagi, osoby autorskie, strona główna). */
export const isListed = (post: Post) => !post.data.hidden;
export const isOnHomepage = (post: Post) => isListed(post) && !post.data.excludeFromHomepage;

/**
 * Pełna lista tagów wpisu: jawne `tags` + automatycznie dopinane `mainTag` (dział)
 * oraz tag numeru ze strony wskazanej przez `releasePost` (bez technicznego tagu „wydania”).
 */
export function effectiveTags(post: Post, postBySlug?: Map<string, Post>): string[] {
  const result = new Set(post.data.tags);
  if (post.data.mainTag) result.add(post.data.mainTag);
  if (post.data.releasePost && postBySlug) {
    const release = postBySlug.get(post.data.releasePost);
    if (release) {
      for (const tag of release.data.tags) {
        if (tag !== 'wydania') result.add(tag);
      }
    }
  }
  return [...result];
}

/** Widoczne wpisy z danym tagiem (strona tagu powstaje tylko, gdy są jakieś). */
export const postsWithTag = (posts: Post[], tag: string, postBySlug?: Map<string, Post>) => {
  const lookup = postBySlug ?? new Map(posts.map((post) => [post.id, post]));
  return posts.filter((post) => isListed(post) && effectiveTags(post, lookup).includes(tag));
};

const newestFirst = (a: Post, b: Post) =>
  b.data.date.getTime() - a.data.date.getTime() || (b.data.publiiId ?? 0) - (a.data.publiiId ?? 0);

export async function getPosts() {
  const posts = await getCollection('posts', ({ data }) => !data.draft);
  return posts.sort(newestFirst);
}

export async function getPages() {
  return getCollection('pages', ({ data }) => !data.draft);
}

export async function getLookups() {
  const [posts, tags, authors] = await Promise.all([getPosts(), getCollection('tags'), getCollection('authors')]);
  const postBySlug = new Map(posts.map((post) => [post.id, post]));

  // Automatyczna nawigacja ◁ ▷ wyliczana z pola `readingOrder` na stronach numerów
  const orderNavBySlug = new Map<string, { prev?: Post; next?: Post; release: Post }>();
  for (const issue of posts) {
    const order = issue.data.readingOrder;
    if (!order?.length) continue;
    for (let i = 0; i < order.length; i++) {
      const slug = order[i];
      const prev = i === 0 ? issue : postBySlug.get(order[i - 1]);
      const next = i === order.length - 1 ? issue : postBySlug.get(order[i + 1]);
      orderNavBySlug.set(slug, { prev, next, release: issue });
    }
  }

  return {
    posts,
    tags,
    authors,
    postBySlug,
    orderNavBySlug,
    postByPubliiId: new Map(
      posts.flatMap((post) => (post.data.publiiId === undefined ? [] : [[post.data.publiiId, post] as const])),
    ),
    tagBySlug: new Map(tags.map((tag) => [tag.id, tag])),
    authorBySlug: new Map(authors.map((author) => [author.id, author])),
  };
}

export type Lookups = Awaited<ReturnType<typeof getLookups>>;
