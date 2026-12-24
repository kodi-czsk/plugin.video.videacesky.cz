# -*- coding: UTF-8 -*-
# /*
# *      Copyright (C) 2013 Libor Zoubek
# *
# *
# *  This Program is free software; you can redistribute it and/or modify
# *  it under the terms of the GNU General Public License as published by
# *  the Free Software Foundation; either version 2, or (at your option)
# *  any later version.
# *
# *  This Program is distributed in the hope that it will be useful,
# *  but WITHOUT ANY WARRANTY; without even the implied warranty of
# *  MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE. See the
# *  GNU General Public License for more details.
# *
# *  You should have received a copy of the GNU General Public License
# *  along with this program; see the file COPYING.  If not, write to
# *  the Free Software Foundation, 675 Mass Ave, Cambridge, MA 02139, USA.
# *  http://www.gnu.org/copyleft/gpl.html
# *
# */

import base64
import glob
import gzip
import html
import http.client
import json
import os
import re
import urllib.error
import urllib.parse
import urllib.request
import zlib

import util
from contentprovider.provider import ContentProvider
from provider import ResolveException

RELATED = '#related#'

# The site has no list of its tags, these are the general ones.
TAGS = (
    ('Zábavná', 'zabavne'),
    ('Naučná', 'naucna'),
    ('Filmy a seriály', 'filmy-a-serialy'),
    ('Legendární videa', 'legendarni-videa'),
    ('Skeče', 'skece'),
    ('Talk show', 'talkshow'),
    ('Webseriály', 'webserialy'),
    ('Stand-up', 'stand-up'),
    ('Hry', 'hry'),
    ('Hudba', 'hudba'),
    ('Animované', 'animovane'),
    ('Parodie', 'parodie'),
    ('Krátkometrážní filmy', 'kratkometrazni-filmy'),
    ('Trailery', 'trailery'),
    ('Reklamy', 'reklamy'),
    ('Technologie', 'technologie'),
    ('Historie', 'historie'),
)


def page_rows(page):
    """Decodes the data Next.js embeds in a page, returns {row id: decoded JSON or plain text}."""
    data = b''
    for kind, chunk in re.findall(r'self\.__next_f\.push\(\[([13]),("(?:[^"\\]|\\.)*")\]\)', page, re.DOTALL):
        chunk = json.loads(chunk)
        # chunks which are not valid UTF-8 on their own (e.g. a split character) are sent as base64
        data += base64.b64decode(chunk) if kind == '3' else chunk.encode('utf-8')
    rows = {}
    pos = 0
    while True:
        colon = data.find(b':', pos)
        if colon < 0:
            return rows
        key = data[pos:colon].decode('utf-8').strip()
        text = re.compile(rb'T([0-9a-f]+),').match(data, colon + 1)
        if text:
            # text row: its length is in bytes and no newline follows it
            pos = text.end() + int(text.group(1), 16)
            rows[key] = data[text.end():pos].decode('utf-8', errors='replace')
            continue
        end = data.find(b'\n', colon)
        end = len(data) if end < 0 else end
        try:
            rows[key] = json.loads(data[colon + 1:end])
        except ValueError:
            pass  # module references and hints, not needed here
        pos = end + 1


def find_dicts(node, *keys):
    """Yields all dictionaries inside of node which have all the keys."""
    if isinstance(node, dict):
        if all(key in node for key in keys):
            yield node
        node = list(node.values())
    if isinstance(node, list):
        for child in node:
            yield from find_dicts(child, *keys)


def dereference(value, rows):
    """Long texts are kept in separate rows, the value is then just a reference to it."""
    if isinstance(value, str) and re.match(r'\$[0-9a-f]+$', value):
        return rows.get(value[1:])
    return value


def strip_tags(text):
    return html.unescape(re.sub(r'<[^>]+>', '', text or '')).strip()


def to_seconds(duration):
    seconds = 0
    for part in duration.split(':'):
        seconds = seconds * 60 + int(part)
    return seconds


class VideaceskyContentProvider(ContentProvider):
    def __init__(self, username=None, password=None, filter=None, tmp_dir='/tmp'):
        ContentProvider.__init__(self, 'videacesky.cz', 'https://videacesky.cz',
                                 username, password, filter, tmp_dir)

    def capabilities(self):
        return ['categories', 'resolve', 'search', '!download']

    def _request(self, url):
        self.info('request ' + url)
        request = urllib.request.Request(url, headers={'User-Agent': util.UA, 'Accept-Encoding': 'gzip'})
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                data = response.read()
                if response.headers.get('Content-Encoding') == 'gzip':
                    data = gzip.decompress(data)
        except urllib.error.HTTPError as e:
            self.error('%s: %s' % (url, e))
            raise ResolveException('$30001' if e.code == 404 else '$30069')
        except (OSError, EOFError, http.client.HTTPException, zlib.error) as e:
            self.error('%s: %s' % (url, e))
            raise ResolveException('$30069')
        return data.decode('utf-8', errors='replace')

    def categories(self):
        result = [self.dir_item(url='?sort=newest', type='new')]
        for title, url in (('$30063', '?sort=views'),
                           ('$30064', '?sort=rating'),
                           ('$30065', '?sort=discussed'),
                           ('$30066', '?sort=oldest'),
                           ('$30067', 'prokrastinator')):
            result.append(self.dir_item(title, url))
        for title, tag in TAGS:
            result.append(self.dir_item(title, 'tag/' + tag))
        return result

    def search(self, keyword):
        return self.list('hledat/' + urllib.parse.quote(keyword, safe=''))

    def list(self, url):
        if url.startswith(RELATED):
            return self.list_related(self._request(self._url(url[len(RELATED):])))
        return self.list_content(self._request(self._url(url)), url)

    def list_content(self, page, url):
        result = []
        seen = set()
        page = re.sub(r'<(script|style)\b.*?</\1>', '', page, flags=re.DOTALL)
        # every card starts with a link covering it, articles have the same cards as videos
        cards = re.split(r'<a [^>]*?aria-hidden="true" href="(/[^"#]+)">', page)
        for path, card in zip(cards[1::2], cards[2::2]):
            if not path.startswith('/video/') or path in seen:
                continue
            seen.add(path)
            title = re.search(r'<img alt="([^"]*)"', card)
            if not title:
                continue
            image = re.search(r' src="/_next/image\?url=([^&"]+)', card)
            rating = re.search(r'>(\d+)%</span>', card)
            duration = re.search(r'>(\d+(?::\d\d)+)</span>', card)
            # big numbers are shortened, e.g. 9.1K
            views = re.search(r'>(\d[^<]*)(?:<!-- -->\s*)+zhlédnutí', card)
            comments = re.search(r'>(\d[^<]*)(?:<!-- -->\s*)+komentář', card)
            show = re.search(r'href="/(tag/[^"]+)"[^>]*><span[^>]*>([^<]+)<', card)
            # texts of the card: title, description and then the date
            texts = [strip_tags(text) for text in re.findall(r'<span[^>]*>(.*?)</span>', card, re.DOTALL)]
            name = html.unescape(title.group(1))
            plot = ''
            if name in texts:
                texts = texts[texts.index(name) + 1:]
                if show and texts and texts[0] == html.unescape(show.group(2)):
                    texts = texts[1:]
                # the date is followed by the number of views
                if len(texts) > 2 and 'zhlédnutí' in texts[2]:
                    plot = texts[0]
            self._filter(result, self._video(
                path, name, plot,
                urllib.parse.unquote(image.group(1)) if image else '',
                rating.group(1) if rating else None,
                to_seconds(duration.group(1)) if duration else 0,
                views.group(1) if views else None,
                comments.group(1) if comments else None,
                (html.unescape(show.group(2)), show.group(1)) if show else None))

        number = re.search(r'[?&]page=(\d+)', url)
        number = int(number.group(1)) if number else 1
        if number > 1:
            result.append(self.dir_item(url=self._page_url(url, number - 1), type='prev'))
        if re.search(r'href="[^"]*[?;&]page=%d["&]' % (number + 1), page):
            result.append(self.dir_item(url=self._page_url(url, number + 1), type='next'))
        return result

    def list_related(self, page):
        result = []
        seen = set()
        rows = page_rows(page)
        for post in find_dicts(list(rows.values()), 'url', 'name', 'sources', 'type'):
            if post['type'] != 'VIDEO' or post['url'] in seen:
                continue
            seen.add(post['url'])
            source = (post['sources'] or [{}])[0]
            image = source.get('image') or ''
            if not image and source.get('youtubeId'):
                image = 'https://img.youtube.com/vi/%s/0.jpg' % source['youtubeId']
            tag = (post.get('seriesEpisode') or {}).get('tag')
            self._filter(result, self._video(
                '/video/' + post['url'], post['name'],
                strip_tags(dereference(post.get('description'), rows)),
                image,
                int(post['ratingAvg']) if post.get('ratingCount') else None,
                post.get('totalDuration') or sum(s.get('duration') or 0 for s in post['sources'] or []),
                post.get('viewed'),
                post.get('commentsCount'),
                (tag['name'], 'tag/' + tag['url']) if tag else None))
        return result

    def _page_url(self, url, number):
        base, _, query = url.partition('?')
        query = [(k, v) for k, v in urllib.parse.parse_qsl(query) if k != 'page']
        return base + '?' + urllib.parse.urlencode(query + [('page', number)])

    def _video(self, path, name, plot, image, rating, duration, views, comments, show):
        item = self.video_item(url=self._url(path), img=image)
        item['title'] = name
        if show and show[0].lower() not in name.lower():
            item['title'] = '%s: %s' % (show[0], name)
        stats = []
        if rating is not None:
            item['title'] += ' - %s%%' % rating
            stats.append('%s%%' % rating)
        if views is not None:
            stats.append('%sx' % views)
        if comments and comments != '0':
            stats.append('komentáře: %s' % comments)
        item['plot'] = '\n'.join(text for text in (', '.join(stats), plot) if text)
        if duration:
            item['duration'] = duration
        item['menu'] = {'$30060': {'list': RELATED + item['url'], 'action-type': 'list'},
                        '$30068': {'comments': item['url']}}
        if show:
            item['menu']['$30062'] = {'list': show[1], 'action-type': 'list'}
        return item

    def resolve(self, item, captcha_cb=None, select_cb=None, wait_cb=None):
        """Returns list of all parts of the video, most of the videos have just one."""
        page = self._request(self._url(item['url']))
        rows = page_rows(page)

        title = re.search(r'<meta property="og:title" content="([^"]*)"', page)
        title = html.unescape(title.group(1)) if title else self.name
        player = next(find_dicts(list(rows.values()), 'postId', 'sources'), {})
        result = []
        for source in player.get('sources') or []:
            if not source.get('youtubeId'):
                continue
            part = self.video_item(url='plugin://plugin.video.youtube/play/?video_id=' + source['youtubeId'],
                                   img=source.get('image') or '')
            part['title'] = title
            part['surl'] = source['youtubeId']
            part['subs'] = {}
            for subtitles in (source.get('subtitles') or []) + [source.get('activeSubtitles') or {}]:
                content = dereference(subtitles.get('content'), rows)
                if content:
                    part['subs'].setdefault(subtitles.get('language') or 'cs', content)
            result.append(part)
        if not result:
            raise ResolveException('$30001')
        if len(result) > 1:
            for number, part in enumerate(result, 1):
                part['title'] = '%s (%d/%d)' % (title, number, len(result))
        return result

    def comments(self, url):
        """Returns list of all comments as (level, author, date, votes for, votes against, text)."""
        rows = page_rows(self._request(self._url(url)))
        data = next(find_dicts(list(rows.values()), 'comments', 'total'), {})
        result = []

        def add(comments, level):
            for comment in comments or []:
                content = dereference(comment.get('content'), rows)
                if content and not comment.get('isHidden'):
                    author = (comment.get('user') or {}).get('name') or comment.get('userName') or '?'
                    year, month, day = (comment.get('createdAt') or '0-0-0')[:10].split('-')
                    result.append((level, author, '%d. %d. %s' % (int(day), int(month), year),
                                   comment.get('up') or 0, comment.get('down') or 0, strip_tags(content)))
                add(comment.get('replies'), level + 1)

        add(data.get('comments'), 0)
        return result

    def save_subtitles(self, part):
        """Stores subtitles of the video part to files, returns their paths, the Czech ones are the first."""
        result = []
        try:
            os.makedirs(self.tmp_dir, exist_ok=True)
            for old in glob.glob(os.path.join(glob.escape(self.tmp_dir), '*.srt')):
                try:
                    os.remove(old)
                except OSError as e:
                    self.error('%s: %s' % (old, e))
            for lang in sorted(part['subs'], key=lambda lang: (lang != 'cs', lang)):
                # Kodi takes the language from the file name
                name = '%s.%s.srt' % tuple(re.sub(r'[^\w-]', '', value) for value in (part['surl'], lang))
                path = os.path.join(self.tmp_dir, name)
                with open(path, 'w', encoding='utf-8', newline='') as f:
                    f.write(part['subs'][lang])
                result.append(path)
        except OSError as e:
            # the video can be still played without them
            self.error('subtitles: %s' % e)
        return result
