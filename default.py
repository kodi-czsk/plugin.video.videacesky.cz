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
import os
import re
import sys

import xbmc
import xbmcaddon
import xbmcgui
import xbmcplugin
import xbmcvfs

import util
import xbmcprovider
import xbmcutil
from provider import ResolveException

__addon__ = xbmcaddon.Addon()
__language__ = __addon__.getLocalizedString

sys.path.append(os.path.join(__addon__.getAddonInfo('path'), 'resources', 'lib'))
import videacesky

HANDLE = int(sys.argv[1])
PART = '#part='


class VideaceskyXBMCContentProvider(xbmcprovider.XBMContentProvider):
    def run(self, params):
        try:
            return xbmcprovider.XBMContentProvider.run(self, params)
        except ResolveException as e:
            message = str(e)
            if message.startswith('$'):
                message = __language__(int(message[1:]))
            xbmcgui.Dialog().ok(self.provider.name, message)
            if 'play' in params:
                xbmcplugin.setResolvedUrl(HANDLE, False, xbmcgui.ListItem())
            elif 'comments' not in params:
                xbmcplugin.endOfDirectory(HANDLE, False)

    def run_custom(self, params):
        if 'comments' in params:
            self.show_comments(params['comments'])

    def show_comments(self, url):
        comments = self.provider.comments(url)
        if not comments:
            xbmcgui.Dialog().notification(self.provider.name, __language__(30070))
            return
        lines = []
        for level, author, date, up, down, text in comments:
            # do not let Kodi interpret formatting tags written by users
            author, text = (re.sub(r'\[(/?[A-Z]+[^\]]*)\]', r'(\1)', value) for value in (author, text))
            lines.append('%s[B]%s[/B]  %s  +%d/-%d\n%s\n' % ('» ' * level, author, date, up, down, text))
        xbmcgui.Dialog().textviewer('%s (%d)' % (__language__(30068), len(comments)), '\n'.join(lines))

    def do_search(self, what):
        if what in ('', '#'):
            what = xbmcgui.Dialog().input(xbmcutil.__lang__(30003)).strip()
            if not what:
                # canceled, do not save it to the search history
                xbmcplugin.endOfDirectory(HANDLE, False)
                return
        xbmcprovider.XBMContentProvider.do_search(self, what)

    def play(self, item):
        url, _, number = item['url'].partition(PART)
        parts = self.provider.resolve({'url': url})
        if number:
            part = parts[int(number)]
        elif len(parts) == 1:
            part = parts[0]
        else:
            choice = xbmcgui.Dialog().select(xbmcutil.__lang__(30005),
                                             [__language__(30059)] + [p['title'] for p in parts])
            if choice < 0:
                xbmcplugin.setResolvedUrl(HANDLE, False, xbmcgui.ListItem())
                return
            if choice == 0:
                self.play_all(url, parts)
                return
            part = parts[choice - 1]
        self.play_part(part)

    def play_all(self, url, parts):
        playlist = xbmc.PlayList(xbmc.PLAYLIST_VIDEO)
        position = playlist.getposition()
        if 0 <= position < playlist.size() and playlist[position].getPath() == sys.argv[0] + sys.argv[2]:
            # played from a queue, put the other parts right after this one
            self.add_parts(playlist, url, parts, 1, position + 1)
            self.play_part(parts[0])
            return
        # Kodi replaces the playlist with the item being resolved, so it has to be started separately
        xbmcplugin.setResolvedUrl(HANDLE, False, xbmcgui.ListItem())
        playlist.clear()
        self.add_parts(playlist, url, parts, 0, 0)
        xbmc.Player().play(playlist)

    def add_parts(self, playlist, url, parts, first, index):
        # every part goes through this addon again to get its own subtitles
        for number, part in enumerate(parts[first:], first):
            params = self.params()
            params['play'] = url + PART + str(number)
            li = xbmcgui.ListItem(part['title'])
            li.setArt({'thumb': part['img']})
            li.setProperty('IsPlayable', 'true')
            playlist.add(xbmcutil._create_plugin_url(params), li, index + number - first)

    def play_part(self, part):
        li = xbmcgui.ListItem(part['title'], path=part['url'])
        li.setArt({'thumb': part['img']})
        subtitles = self.provider.save_subtitles(part)
        if subtitles:
            li.setSubtitles(subtitles)
        xbmcplugin.setResolvedUrl(HANDLE, True, li)


xbmcplugin.setContent(HANDLE, 'videos')

settings = {'keep-searches': __addon__.getSetting('keep-searches')}
provider = videacesky.VideaceskyContentProvider(tmp_dir=xbmcvfs.translatePath(__addon__.getAddonInfo('profile')))
VideaceskyXBMCContentProvider(provider, settings, __addon__).run(util.params())
