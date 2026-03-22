"""
bot.py
──────
Discord bot — .log / .list / .b / /beautify

The Lua logger body is embedded as base64 so it can never be corrupted
by Python string escaping.  base64.b64decode() returns the exact bytes every
time regardless of quotes, backslashes, or special characters in the Lua.

.log behaviour
──────────────
  User:    .log loadstring(game:HttpGet("https://..."))()`
  Output:  logged.txt = [full logger body]\n[user loadstring on last line]
"""

import asyncio
import base64
import io
import os
from datetime import datetime

import discord
import httpx
from discord import app_commands
from discord.ext import commands

# ─── Beautifier module ────────────────────────────────────────────────────────
from beautifier import (
    run_beautify,
    make_output_filename,
    _fallback_embed,
    _fallback_view,
    _make_discord_file,
    ALLOWED_EXTENSIONS,
    MAX_FILE_BYTES,
)

# ─── Logger body (base64-encoded Lua) ─────────────────────────────────────────
# This is the exact hook logger script.  To update it:
#   import base64; print(base64.b64encode(open("new.lua","rb").read()).decode())
# Then replace the string below.
_LOGGER_BODY: str = base64.b64decode(
    "cHJpbnQoIlttYWRlIGJ5IGN4eXJvY2Mgb24gZGNdIikKd3JpdGVmaWxlKCdsb2dnZWQudHh0Jywn"
    "XG5sb2NhbCBQbGF5ZXJzID0gZ2FtZTpHZXRTZXJ2aWNlKCJQbGF5ZXJzIilcbmxvY2FsIEdhbWVT"
    "ZXR0aW5ncyA9IGdhbWU6R2V0U2VydmljZSgiR2FtZVNldHRpbmdzIilcbmxvY2FsIExvY2FsaXph"
    "dGlvblNlcnZpY2UgPSBnYW1lOkdldFNlcnZpY2UoIkxvY2FsaXphdGlvblNlcnZpY2UiKVxubG9j"
    "YWwgV2ViU29ja2V0U2VydmljZSA9IGdhbWU6R2V0U2VydmljZSgiV2ViU29ja2V0U2VydmljZSIp"
    "XG5sb2NhbCBXZWJTb2NrZXRDbGllbnQgPSBnYW1lOkdldFNlcnZpY2UoIldlYlNvY2tldENsaWVu"
    "dCIpXG5sb2NhbCBIdHRwU2VydmljZSA9IGdhbWU6R2V0U2VydmljZSgiSHR0cFNlcnZpY2UiKVxu"
    "bG9jYWwgVXNlcklucHV0U2VydmljZSA9IGdhbWU6R2V0U2VydmljZSgiVXNlcklucHV0U2Vydmlj"
    "ZSIpXG5sb2NhbCBSdW5TZXJ2aWNlID0gZ2FtZTpHZXRTZXJ2aWNlKCJSdW5TZXJ2aWNlIilcbmxv"
    "Y2FsIFRlbGVwb3J0U2VydmljZSA9IGdhbWU6R2V0U2VydmljZSgiVGVsZXBvcnRTZXJ2aWNlIilc"
    "bicpCgpsb2NhbCBmdW5jdGlvbiBpc3VpbGliKCkKIGxvY2FsIGEgPSBkZWJ1Zy50cmFjZWJhY2so"
    "KQogbG9jYWwgYiA9IGE6bG93ZXIoKTpnc3ViKCclcysnLCcnKQogcmV0dXJuIGI6ZmluZCgnd2lu"
    "ZHVpJykgb3IgYjpmaW5kKCdyYXlmaWVsZCcpIG9yIGI6ZmluZCgnb2JzaWRpYW4nKSBvciBiOmZp"
    "bmQoJ2ludGVyZmFjZScpIG9yIGI6ZmluZCgnbHVuYScpIG9yIGI6ZmluZCgnZmx1ZW50Jykgb3Ig"
    "YjpmaW5kKCdkcmRheScpCmVuZAoKbG9jYWwgZnVuY3Rpb24gZm9ybWF0bG9nKHRleHQpCiBpZiB0"
    "eXBlKHRleHQpIH49ICdzdHJpbmcnIHRoZW4KICBlcnJvcignQmFkIGFncnVtZW50ICMxIHRvIGZv"
    "cm1hdGxvZyAic3RyaW5nIiBleHBlY3RlZCwgZ290OiAnLi50eXBlKHRleHQpKQogIHJldHVybgog"
    "ZW5kCiByZXR1cm4gdGV4dDpnc3ViKCd0YWJsZTogJywnJyk6Z3N1YignZnVuY3Rpb246ICcsJycp"
    "OmdzdWIoJ1VnYycsJ2dhbWUnKTpnc3ViKCdcbicsJycpOmdzdWIoJyVzJXMrJywnOycpOmdzdWIo"
    "JyIiJywnJyk6Z3N1YignRGF0YSBQaW5nJywgJ0RhdGFQaW5nJyk6Z3N1YignV29ya3NwYWNlJywn"
    "d29ya3NwYWNlJyk6Z3N1YignZ2FtZS5QbGF5ZXJzJywnUGxheWVycycpOmdzdWIoJ1RlbGVwb3J0"
    "IFNlcnZpY2UnLCdUZWxlcG9ydFNlcnZpY2UnKTpnc3ViKCdSdW4gU2VydmljZScsJ1J1blNlcnZp"
    "Y2UnKTpnc3ViKCdIdHRwR2V0QXN5bmMnLCdIdHRwR2V0Jyk6Z3N1YignIicsIiciKQplbmQKCmxv"
    "Y2FsIGZ1bmN0aW9uIHRibGZvcm1hdCh0YmwsIGRlcHRoKQogbG9jYWwgZGVwdGggPSBkZXB0aCBv"
    "ciAwCiBsb2NhbCByZXMgPSAnJwogbG9jYWwgZmlyc3QgPSB0cnVlCiBpZiBkZXB0aCA+IDUgdGhl"
    "biByZXR1cm4gJ3RvbyBiaWcgdG8gZGlzcGxheScgZW5kCiBpZiB0eXBlKHRibCkgfj0gJ3RhYmxl"
    "JyB0aGVuCiAgcmVzID0gJyInLi50b3N0cmluZyh0YmwpLi4nIicKICBpZiByZXMgPT0gJyJuaWwi"
    "JyB0aGVuCiAgIHJlcyA9ICcnCiAgZW5kCiAgcmV0dXJuIHJlcwogZW5kCiBmb3IgaSwgdiBpbiBw"
    "YWlycyh0YmwpIGRvCiAgaWYgbm90IGZpcnN0IHRoZW4gcmVzID0gcmVzIC4uICcsICcgZW5kCiAg"
    "Zmlyc3QgPSBmYWxzZQogIGlmIHR5cGUoaSkgPT0gJ3N0cmluZycgdGhlbgogICByZXMgPSByZXMg"
    "Li4gaSAuLiAnID0gJwogIGVuZAogIGlmIHR5cGUoaSkgPT0gJ3RhYmxlJyB0aGVuCiAgIHJlcyA9"
    "IHJlcyAuLiB0Ymxmb3JtYXQodiwgZGVwdGggKyAxKQogIGVsc2UKICAgcmVzID0gcmVzIC4uIHRv"
    "c3RyaW5nKHYpCiAgZW5kCiBlbmQKIHJldHVybiByZXMgLi4gJycKZW5kCgpsb2NhbCBUcmFjayA9"
    "IHt9CmxvY2FsIGtpcmtlZCA9IHt9CmxvY2FsIGZ1bmN0aW9uIGtpcmsoZmVtLCBib3kpCiByZXR1"
    "cm4gZmVtIC4uICc7JyAuLiBib3kKZW5kCmxvY2FsIGNhY2hlID0gJycKbG9jYWwgdXB2YWxzY2Fj"
    "aGUgPSAnJwpsb2NhbCBmb3JtYXRlZGNhY2hlID0gJycKbG9jYWwgbG9nY291bnQgPSAxCmxvY2Fs"
    "IGZ1bmN0aW9uIGxvZyh1cHZhbHMsIC4uLikKIHVwdmFscyA9IHVwdmFscyBvciAnbmlsJwogdXB2"
    "YWxzID0gZm9ybWF0bG9nKHRvc3RyaW5nKHVwdmFscykpCiBpZiAjdXB2YWxzID4gMTAwIHRoZW4K"
    "ICBsb2NhbCBob2xkZXIgPSAjdXB2YWxzCiAgdXB2YWxzID0gdXB2YWxzOnN1YigxLDUwKSAuLiAn"
    "Li4uICgnIC4uIGhvbGRlciAuLiAnIGNoYXJhY3RlciByZW1haW5pbmcpJwogZW5kCiBsb2NhbCBh"
    "cmdzID0gLi4uCiBsb2NhbCBmb3JtYXRlZCA9IGZvcm1hdGxvZyh0b3N0cmluZyhhcmdzKSkKIGxv"
    "Y2FsIGxvZ2dlZCA9IGZvcm1hdGVkCiBpZiBsb2dnZWQgPT0gY2FjaGUgdGhlbgogIHJldHVybgog"
    "ZW5kCiBpZiBmb3JtYXRlZCA9PSBmb3JtYXRlZGNhY2hlIGFuZCB1cHZhbHMgPT0gdXB2YWxzY2Fj"
    "aGUgdGhlbgogIHJldHVybgogZW5kCiBsb2NhbCBjaGFybGlla2lyayA9IGtpcmsobG9nZ2VkLCB1"
    "cHZhbHMpCiBpZiBraXJrZWRbY2hhcmxpZWtpcmtdIHRoZW4KICByZXR1cm4KIGVuZAogaWYgdXB2"
    "YWxzOmZpbmQoJ1NpZ25hbCcpIHRoZW4KICBsb2dnZWQgPSBmb3JtYXRlZCAuLiAnOkNvbm5lY3Qo"
    "ZnVuY3Rpb24oLi4uKWVuZCknCiBlbmQKIGlmIGxvZ2dlZDpmaW5kKCdnYW1lOkh0dHBHZXQnKSB0"
    "aGVuCiAgbG9nZ2VkID0gJ2xvYWRzdHJpbmcoJy4uZm9ybWF0ZWQuLicpKCknCiBlbmQKIGlmIGxv"
    "Z2NvdW50ID4gMzYwMDAgdGhlbgogIGdhbWU6c2h1dGRvd24oKQogIHJldHVybgogZW5kCiBpZiBs"
    "b2dnZWQ6ZmluZCgnSXNBJykgdGhlbgogIHJldHVybgogZW5kCiBsb2djb3VudCArPSAxCiBjYWNo"
    "ZSA9IGxvZ2dlZAogdXB2YWxzY2FjaGUgPSB1cHZhbHMKIGZvcm1hdGVkY2FjaGUgPSBmb3JtYXRl"
    "ZAoga2lya2VkW2NoYXJsaWVraXJrXSA9IHRydWUKIGFwcGVuZGZpbGUoJ2xvZ2dlZC50eHQnLGxv"
    "Z2dlZC4uJ1xuJykKZW5kCgppc2Z1bmN0aW9uaG9va2VkID0gbmlsCnJlc3RvcmVmdW5jdGlvbiA9"
    "IG5pbAoKZnVuY3Rpb24gR2xvYmFsU2NhbigpCiBmb3IgaSwgdiBpbiBwYWlycyhfRykgZG8KICBs"
    "b2coJ19HIFNjYW4nLCAnX0cuJy4uaS4uJyA9ICcuLnRibGZvcm1hdCh2KSkKIGVuZAplbmQKCmZ1"
    "bmN0aW9uIEdlbnZTY2FuKCkKIGZvciBpLCB2IGluIHBhaXJzKGdldGdlbnYoKSkgZG8KICBsb2co"
    "J2dldGdlbnYgU2NhbicsICdnZXRnZW52KCkuJy4uaS4uJyA9ICcuLnRibGZvcm1hdCh2KSkKIGVu"
    "ZAplbmQKCmxvY2FsIG9sZHNldGZmbGFnID0gY2xvbmVmdW5jdGlvbihzZXRmZmxhZykKc2V0ZmZs"
    "YWcgPSBuZXdjY2xvc3VyZShmdW5jdGlvbihmbGFnLCBzdGF0ZSkKIGxvY2FsIHVwdmFscyA9IG9s"
    "ZHNldGZmbGFnKGZsYWcsIHN0YXRlKQogbG9nKHVwdmFscywnc2V0ZmZsYWcoIicuLmZsYWcuLici"
    "LCAnLi4nIicuLnN0YXRlLi4nIiknKQogcmV0dXJuIHVwdmFscwplbmQpCgppZiBodHRwIGFuZCBo"
    "dHRwLnJlcXVlc3QgdGhlbgogc2V0cmVhZG9ubHkoaHR0cCwgZmFsc2UpCiBodHRwLnJlcXVlc3Qg"
    "PSBuaWwKIHNldHJlYWRvbmx5KGh0dHAsIGZhbHNlKQplbmQKbG9jYWwgb2xkcmVxdWVzdCA9IHJl"
    "cXVlc3QKcmVxdWVzdCA9IG5ld2NjbG9zdXJlKGZ1bmN0aW9uKGRhdGEpCiBsb2NhbCB1cHZhbHMg"
    "PSBvbGRyZXF1ZXN0KGRhdGEpCiBsb2NhbCBtZW93ID0gZGF0YS5Cb2R5CiBpZiB0eXBlKGRhdGEu"
    "Qm9keSkgPT0gJ3N0cmluZycgdGhlbgogIGlmIGRhdGEuQm9keTpzdWIoMSwxKSA9PSAneycgYW5k"
    "IGRhdGEuQm9keTpzdWIoLTEpID09ICd9JyB0aGVuCiAgIG1lb3cgPSBkYXRhLkJvZHkKICBlbHNl"
    "CiAgIG1lb3cgPSAnIicuLmRhdGEuQm9keS4uJyInCiAgZW5kCiBlbHNlaWYgdHlwZShkYXRhLkJv"
    "ZHkpID09ICd0YWJsZScgdGhlbgogIG1lb3cgPSAnZ2FtZTpHZXRTZXJ2aWNlKCJIdHRwU2Vydmlj"
    "ZSIpOkpTT05FbmNvZGUoJy4udGJsZm9ybWF0KGRhdGEuQm9keSkuLicpJwogZWxzZQogIG1lb3cg"
    "PSB0b3N0cmluZyhkYXRhLkJvZHkpCiBlbmQKIGxvY2FsIG1lb3dtZW93ID0gJ3snCiBsb2NhbCBm"
    "aXJzdCA9IHRydWUKIGlmIGRhdGEuSGVhZGVycyB0aGVuCiAgZm9yIGksIHYgaW4gcGFpcnMoZGF0"
    "YS5IZWFkZXJzKSBkbwogICBpZiBub3QgZmlyc3QgdGhlbiBtZW93bWVvdyA9IG1lb3dtZW93IC4u"
    "ICcsICcgZW5kCiAgIGZpcnN0ID0gZmFsc2UKICAgbWVvd21lb3cgPSBtZW93bWVvdyAuLiAnWyIn"
    "Li5pLi4nIl0gPSAiJy4udi4uJyInCiAgZW5kCiBlbmQKIG1lb3dtZW93ID0gbWVvd21lb3cgLi4g"
    "J30nCiBsb2codXB2YWxzLCAncmVxdWVzdCh7XG4gVXJsID0gIicuLmRhdGEuVXJsLi4nIixcbiBN"
    "ZXRob2QgPSAiJy4uZGF0YS5NZXRob2QuLiciLFxuIEJvZHkgPSAnLi5tZW93Li4nLFxuIEhlYWRl"
    "cnMgPSAnLi5tZW93bWVvdy4uJ1xufSknKQogcmV0dXJuIHVwdmFscwplbmQpCgpsb2NhbCBvbGRs"
    "ID0gY2xvbmVmdW5jdGlvbihsb2Fkc3RyaW5nKQpob29rZnVuY3Rpb24obG9hZHN0cmluZywgZnVu"
    "Y3Rpb24oc3RyKQogaWYgdHJ1ZSB0aGVuCiAgd3JpdGVmaWxlKG1hdGgucmFuZG9tKDEsOTk5KS4u"
    "Jy50eHQnLCBzdHIpCiAgd2Fybid4ZCcKIGVuZAogcmV0dXJuIG9sZGwoc3RyKQplbmQpCgpsb2Nh"
    "bCB3c3MgPSBnYW1lOkdldFNlcnZpY2UoJ1dlYlNvY2tldFNlcnZpY2UnKQpsb2NhbCBvbGR3c3Nj"
    "YyA9IGNsb25lZnVuY3Rpb24od3NzLkNyZWF0ZUNsaWVudCkKaG9va2Z1bmN0aW9uKGdhbWUuV2Vi"
    "U29ja2V0U2VydmljZS5DcmVhdGVDbGllbnQsIGZ1bmN0aW9uKF8sIHVybCkKIHdhcm4oJ1dTUycp"
    "CiBpZiBub3QgdXJsOmxvd2VyKCk6ZmluZCdsdWFybW9yJyB0aGVuCiAgbG9nKCdpZGsgaSBmb3Vu"
    "ZCBsdWFybW9yIHVzZSB0aGlzIHhkJywgJ1dlYnNvY2tldFNlcnZpY2U6Q3JlYXRlQ2xpZW50KCJX"
    "ZWJTb2NrZXRTZXJ2aWNlIiwiJy4udXJsLi4nIiknKQogZW5kCiByZXR1cm4gb2xkd3NzY2MoXywg"
    "dXJsKQplbmQpCgpJbnN0YW5jZSA9IEluc3RhbmNlIG9yIHt9CmxvY2FsIG9sZGluc3RhbmNlbmV3"
    "ID0gY2xvbmVmdW5jdGlvbihJbnN0YW5jZS5uZXcpCnNldHJlYWRvbmx5KEluc3RhbmNlLCBmYWxz"
    "ZSkKSW5zdGFuY2UubmV3ID0gbmV3Y2Nsb3N1cmUoZnVuY3Rpb24obmFtZSwgcGFyZW50KQogaWYg"
    "Y2hlY2tjYWxsZXIoKSBhbmQgbm90IGlzdWlsaWIoKSB0aGVuCiAgbG9jYWwgdXB2YWxzID0gb2xk"
    "aW5zdGFuY2VuZXcobmFtZSwgcGFyZW50KQogIGxvY2FsIGEgPSBkZWJ1Zy5nZXRpbmZvKDIsJ1Ns"
    "JykKICBpZiBhIGFuZCBhLnNvdXJjZTpmaW5kKCdAJykgdGhlbgogICBsb2codXB2YWxzLCAnbG9j"
    "YWwgYSA9IEluc3RhbmNlLm5ldygiJy4ubmFtZS4uJyIpJykKICBlbHNlCiAgIGxvY2FsIGIgPSB0"
    "b3N0cmluZyhuYW1lKQogICBUcmFja1t1cHZhbHNdID0gYgogICBsb2codXB2YWxzLCAnbG9jYWwg"
    "Jy4uYi4uJyA9IEluc3RhbmNlLm5ldygiJy4ubmFtZS4uJyIpJykKICBlbmQKICByZXR1cm4gdXB2"
    "YWxzCiBlbmQKIHJldHVybiBvbGRpbnN0YW5jZW5ldyhuYW1lLCBwYXJlbnQpCmVuZCkKCmxvY2Fs"
    "IG10ID0gZ2V0cmF3bWV0YXRhYmxlKGdhbWUpCmxvY2FsIG9sZGluZGV4ID0gY2xvbmVmdW5jdGlv"
    "bihtdC5fX2luZGV4KQpsb2NhbCBvbGRuYW1lY2FsbCA9IGNsb25lZnVuY3Rpb24obXQuX19uYW1l"
    "Y2FsbCkKbG9jYWwgb2xkbmV3aW5kZXggPSBjbG9uZWZ1bmN0aW9uKG10Ll9fbmV3aW5kZXgpCmhv"
    "b2ttZXRhbWV0aG9kKGdhbWUsJ19faW5kZXgnLG5ld2NjbG9zdXJlKGZ1bmN0aW9uKHNlbGYsIHYs"
    "IC4uLikKIGlmIGNoZWNrY2FsbGVyKCkgYW5kIG5vdCBpc3VpbGliKCkgdGhlbgogIGxvY2FsIHVw"
    "dmFscyA9IG9sZGluZGV4KHNlbGYsIHYsIC4uLikKICBsb2NhbCBmb3JtYXRlZCA9IHRibGZvcm1h"
    "dCguLi4pCiAgaWYgdiA9PSAnQ2hhcmFjdGVyJyB0aGVuCiAgIGxvZygnTG9jYWxQbGF5ZXIuQ2hh"
    "cmFjdGVyJywgc2VsZjpHZXRGdWxsTmFtZSgpLi4nLicuLnYpCiAgIHJldHVybiB1cHZhbHMKICBl"
    "bmQKICBpZiB2ID09ICdHZXRTZXJ2aWNlJyB0aGVuIHJldHVybiB1cHZhbHMgZW5kCiAgaWYgdiA9"
    "PSAnSHR0cEdldCcgdGhlbiByZXR1cm4gdXB2YWxzIGVuZAogIGlmIHYgPT0gJ0pTT05EZWNvZGUn"
    "IHRoZW4gcmV0dXJuIHVwdmFscyBlbmQKICBpZiB2ID09ICdDb3JlR3VpJyB0aGVuIHJldHVybiB1"
    "cHZhbHMgZW5kCiAgaWYgdiA9PSAnSlNPTkVuY29kZScgdGhlbiByZXR1cm4gdXB2YWxzIGVuZAog"
    "IGlmIHYgPT0gJ0pvYklkJyB0aGVuIGxvZygnZ2FtZS5Kb2JJZCcsIHNlbGY6R2V0RnVsbE5hbWUo"
    "KS4uJy4nLi52KSByZXR1cm4gdXB2YWxzIGVuZAogIGlmIHYgPT0gJ1BsYWNlSWQnIHRoZW4gbG9n"
    "KCdnYW1lLlBsYWNlSWQnLCBzZWxmOkdldEZ1bGxOYW1lKCkuLicuJy4udikgcmV0dXJuIHVwdmFs"
    "cyBlbmQKICBpZiB2ID09ICdXYWl0Rm9yQ2hpbGQnIHRoZW4gcmV0dXJuIHVwdmFscyBlbmQKICBp"
    "ZiB2ID09ICdGaW5kRmlyc3RDaGlsZCcgdGhlbiByZXR1cm4gdXB2YWxzIGVuZAogIGlmIHYgPT0g"
    "J0Rlc2NlbmRhbnRSZW1vdmluZycgdGhlbiByZXR1cm4gdXB2YWxzIGVuZAogIGlmIHRvc3RyaW5n"
    "KHVwdmFscyk6ZmluZCgnZnVuY3Rpb246JykgdGhlbgogICBsb2codXB2YWxzLCBzZWxmOkdldEZ1"
    "bGxOYW1lKCkuLic6Jy4udi4uJygnLi5mb3JtYXRlZC4uJyknKQogICByZXR1cm4gdXB2YWxzCiAg"
    "ZW5kCiAgbG9nKHVwdmFscywgc2VsZjpHZXRGdWxsTmFtZSgpLi4nLicuLnYpCiAgcmV0dXJuIHVw"
    "dmFscwogZW5kCiByZXR1cm4gb2xkaW5kZXgoc2VsZiwgdiwgLi4uKQplbmQpKQpob29rbWV0YW1l"
    "dGhvZChnYW1lLCAnX19uYW1lY2FsbCcsIG5ld2NjbG9zdXJlKGZ1bmN0aW9uKHNlbGYsIC4uLikK"
    "IGlmIGNoZWNrY2FsbGVyKCkgYW5kIG5vdCBpc3VpbGliKCkgYW5kIGdldG5hbWVjYWxsbWV0aG9k"
    "KCkgfj0gJ0dldEZ1bGxOYW1lJyB0aGVuCiAgbG9jYWwgaW5zdGFuY2UgPSB0b3N0cmluZyhzZWxm"
    "KQogIGlmIHR5cGUoaW5zdGFuY2UpID09ICdJbnN0YW5jZScgdGhlbgogICBpbnN0YW5jZSA9IG9s"
    "ZG5hbWVjYWxsKGluc3RhbmNlLCAnR2V0RnVsbE5hbWUnKQogIGVuZAogIGxvY2FsIHVwdmFscyA9"
    "IG9sZG5hbWVjYWxsKHNlbGYsIC4uLikKICBsb2NhbCBhcmdzID0gey4uLn0KICBsb2NhbCBmb3Jt"
    "YXRlZCA9IHRibGZvcm1hdChhcmdzKQogIGlmIGdldG5hbWVjYWxsbWV0aG9kKCkgPT0gJ0dldFNl"
    "cnZpY2UnIHRoZW4KICAgbG9nKHVwdmFscywgJ2dhbWU6R2V0U2VydmljZSgiJy4uYXJnc1sxXS4u"
    "JyIpJykKICAgcmV0dXJuIHVwdmFscwogIGVuZAogIGlmIGdldG5hbWVjYWxsbWV0aG9kKCkgPT0g"
    "J1dhaXRGb3JDaGlsZCcgdGhlbgogICBsb2codXB2YWxzLCBpbnN0YW5jZS4uJzpXYWl0Rm9yQ2hp"
    "bGQoIicuLmFyZ3NbMV0uLiciKScpCiAgIHJldHVybiB1cHZhbHMKICBlbmQKICBpZiBnZXRuYW1l"
    "Y2FsbG1ldGhvZCgpID09ICdGaW5kRmlyc3RDaGlsZCcgdGhlbgogICBsb2codXB2YWxzLCBpbnN0"
    "YW5jZS4uJzpGaW5kRmlyc3RDaGlsZCgiJy4uYXJnc1sxXS4uJyIpJykKICAgcmV0dXJuIHVwdmFs"
    "cwogIGVuZAogIGlmIGdldG5hbWVjYWxsbWV0aG9kKCkgPT0gJ0h0dHBHZXQnIHRoZW4KICAgbG9n"
    "KHVwdmFscywgJ2dhbWU6SHR0cEdldCgiJy4uYXJnc1sxXS4uJyIsIHRydWUpJykKICAgcmV0dXJu"
    "IHVwdmFscwogIGVuZAogIGxvZyh1cHZhbHMsIGluc3RhbmNlLi4nOicuLmdldG5hbWVjYWxsbWV0"
    "aG9kKCkuLicoIicuLmZvcm1hdGVkLi4nIiknKQogIHJldHVybiB1cHZhbHMKIGVuZAogcmV0dXJu"
    "IG9sZG5hbWVjYWxsKHNlbGYsIC4uLikKZW5kKSkKaG9va21ldGFtZXRob2QoZ2FtZSwgJ19fbmV3"
    "aW5kZXgnLCBuZXdjY2xvc3VyZShmdW5jdGlvbihzZWxmLCBpLCB2KQogaWYgY2hlY2tjYWxsZXIo"
    "KSBhbmQgbm90IGlzdWlsaWIoKSB0aGVuCiAgbG9jYWwgdXB2YWxzID0gb2xkbmV3aW5kZXgoc2Vs"
    "ZiwgaSwgdikKICBsb2NhbCBhID0gVHJhY2tbc2VsZl0KICBsb2NhbCBiID0gdG9zdHJpbmcoaSkK"
    "ICBsb2NhbCBjID0gdG9zdHJpbmcodHlwZW9mKHYpKSBvciAnVW5rbm93bicKICBsb2NhbCBkID0g"
    "dG9zdHJpbmcodikKICBpZiBhIHRoZW4KICAgaWYgYiB0aGVuCiAgICBpZiBjID09ICdJbnN0YW5j"
    "ZScgdGhlbgogICAgIGxvZyh1cHZhbHMsIGEuLicuJy4uYi4uJyA9ICcuLnY6R2V0RnVsbE5hbWUo"
    "KSkKICAgIGVsc2VpZiBjID09ICdudW1iZXInIHRoZW4KICAgICBsb2codXB2YWxzLCBhLi4nLicu"
    "LmIuLicgPSAnLi5kKQogICAgZWxzZWlmIGMgPT0gJ3N0cmluZycgdGhlbgogICAgIGxvZyh1cHZh"
    "bHMsIGEuLicuJy4uYi4uJyA9ICInLi5kLi4nIicpCiAgICBlbHNlaWYgYyA9PSAnYm9vbGVhbicg"
    "dGhlbgogICAgIGxvZyh1cHZhbHMsIGEuLicuJy4uYi4uJyA9ICcuLmQpCiAgICBlbHNlaWYgYyA9"
    "PSAnQ29sb3IzJyB0aGVuCiAgICAgbG9nKHVwdmFscywgYS4uJy4nLi5iLi4nID0gQ29sb3IzLm5l"
    "dygnLi5kLi4nKScpCiAgICBlbHNlaWYgYyA9PSAnQ0ZyYW1lJyB0aGVuCiAgICAgbG9nKHVwdmFs"
    "cywgYS4uJy4nLi5iLi4nID0gQ0ZyYW1lLm5ldygnLi5kLi4nKScpCiAgICBlbHNlaWYgYyA9PSAn"
    "VmVjdG9yMycgdGhlbgogICAgIGxvZyh1cHZhbHMsIGEuLicuJy4uYi4uJyA9IFZlY3RvcjMubmV3"
    "KCcuLmQuLicpJykKICAgIGVsc2VpZiBjID09ICdVRGltMicgdGhlbgogICAgIGxvZyh1cHZhbHMs"
    "IGEuLicuJy4uYi4uJyA9IFVEaW0yLm5ldygnLi5kOmdzdWIoJ3snLCcnKTpnc3ViKCd9JywnJyku"
    "LicpJykKICAgIGVsc2VpZiBjID09ICdWZWN0b3IyJyB0aGVuCiAgICAgbG9nKHVwdmFscywgYS4u"
    "Jy4nLi5iLi4nID0gVmVjdG9yMi5uZXcoJy4uZC4uJyknKQogICAgZWxzZWlmIGMgPT0gJ1VEaW0n"
    "IHRoZW4KICAgICBsb2codXB2YWxzLCBhLi4nLicuLmIuLicgPSBVRGltLm5ldygnLi5kLi4nKScp"
    "CiAgICBlbHNlaWYgYyA9PSAnRW51bUl0ZW0nIHRoZW4KICAgICBsb2codXB2YWxzLCBhLi4nLicu"
    "LmIuLicgPSAnLi5kKQogICAgZWxzZWlmIGMgPT0gJ0NvbG9yU2VxdWVuY2UnIHRoZW4KICAgICBs"
    "b2codXB2YWxzLCBhLi4nLicuLmIuLicgPSBDb2xvclNlcXVlbmNlLm5ldygnLi5kOmdzdWIoJyVz"
    "KycsJywnKS4uJyknKQogICAgZWxzZQogICAgIGxvZyh1cHZhbHMsIGEuLicuJy4uYi4uJyA9ICcu"
    "LidbJy4uYy4uJ10gJy4uZCkKICAgIGVuZAogICBlbmQKICBlbHNlCiAgIGlmIGIgdGhlbgogICAg"
    "aWYgYyA9PSAnSW5zdGFuY2UnIHRoZW4KICAgICBsb2codXB2YWxzLCAnYS4nLi5iLi4nID0gJy4u"
    "djpHZXRGdWxsTmFtZSgpKQogICAgZWxzZWlmIGMgPT0gJ251bWJlcicgdGhlbgogICAgIGxvZyh1"
    "cHZhbHMsICdhLicuLmIuLicgPSAnLi5kKQogICAgZWxzZWlmIGMgPT0gJ3N0cmluZycgdGhlbgog"
    "ICAgIGxvZyh1cHZhbHMsICdhLicuLmIuLicgPSAiJy4uZC4uJyInKQogICAgZWxzZWlmIGMgPT0g"
    "J2Jvb2xlYW4nIHRoZW4KICAgICBsb2codXB2YWxzLCAnYS4nLi5iLi4nID0gJy4uZCkKICAgIGVs"
    "c2VpZiBjID09ICdDb2xvcjMnIHRoZW4KICAgICBsb2codXB2YWxzLCAnYS4nLi5iLi4nID0gQ29s"
    "b3IzLm5ldygnLi5kLi4nKScpCiAgICBlbHNlaWYgYyA9PSAnQ0ZyYW1lJyB0aGVuCiAgICAgbG9n"
    "KHVwdmFscywgJ2EuJy4uYi4uJyA9IENGcmFtZS5uZXcoJy4uZC4uJyknKQogICAgZWxzZWlmIGMg"
    "PT0gJ1ZlY3RvcjMnIHRoZW4KICAgICBsb2codXB2YWxzLCAnYS4nLi5iLi4nID0gVmVjdG9yMy5u"
    "ZXcoJy4uZC4uJyknKQogICAgZWxzZWlmIGMgPT0gJ1VEaW0yJyB0aGVuCiAgICAgbG9nKHVwdmFs"
    "cywgJ2EuJy4uYi4uJyA9IFVEaW0yLm5ldygnLi5kOmdzdWIoJ3snLCcnKTpnc3ViKCd9JywnJyku"
    "LicpJykKICAgIGVsc2VpZiBjID09ICdWZWN0b3IyJyB0aGVuCiAgICAgbG9nKHVwdmFscywgJ2Eu"
    "Jy4uYi4uJyA9IFZlY3RvcjIubmV3KCcuLmQuLicpJykKICAgIGVsc2VpZiBjID09ICdVRGltJyB0"
    "aGVuCiAgICAgbG9nKHVwdmFscywgJ2EuJy4uYi4uJyA9IFVEaW0ubmV3KCcuLmQuLicpJykKICAg"
    "IGVsc2VpZiBjID09ICdFbnVtSXRlbScgdGhlbgogICAgIGxvZyh1cHZhbHMsICdhLicuLmIuLicg"
    "PSAnLi5kKQogICAgZWxzZWlmIGMgPT0gJ0NvbG9yU2VxdWVuY2UnIHRoZW4KICAgICBsb2codXB2"
    "YWxzLCAnYS4nLi5iLi4nID0gQ29sb3JTZXF1ZW5jZS5uZXcoJy4uZDpnc3ViKCclcysnLCcsJyku"
    "LicpJykKICAgIGVsc2UKICAgICBsb2codXB2YWxzLCBhLi4nLicuLmIuLicgPSAnLi4nWycuLmMu"
    "LiddICcuLmQpCiAgICBlbmQKICAgZW5kCiAgZW5kCiAgcmV0dXJuIHVwdmFscwogZW5kCiByZXR1"
    "cm4gb2xkbmV3aW5kZXgoc2VsZiwgaSwgdikKZW5kKSkKCmdhbWUuRGVzY2VuZGFudFJlbW92aW5n"
    "OkNvbm5lY3QoZnVuY3Rpb24oYSkKIFRyYWNrW2FdID0gbmlsCmVuZCkKCmxvY2FsIG9sZHByaW50"
    "ID0gcHJpbnQKcHJpbnQgPSBuZXdjY2xvc3VyZShmdW5jdGlvbiguLi4pCiBpZiBjaGVja2NhbGxl"
    "cigpIGFuZCBub3QgaXN1aWxpYigpIHRoZW4KICBsb2NhbCBhcmdzID0gey4uLn0KICBsb2NhbCBm"
    "b3JtYXRlZCA9IHt9CiAgZm9yIGkgPSAxLCBzZWxlY3QoJyMnLCAuLi4pIGRvCiAgIGxvY2FsIHYg"
    "PSBhcmdzW2ldCiAgIGlmIHR5cGUodikgPT0gJ3RhYmxlJyB0aGVuCiAgICBmb3JtYXRlZFtpXSA9"
    "IHRibGZvcm1hdCh2KQogICBlbHNlCiAgICBmb3JtYXRlZFtpXSA9IHRvc3RyaW5nKHYpCiAgIGVu"
    "ZAogIGVuZAogIGxvY2FsIHVwdmFscyA9IG9sZHByaW50KC4uLikKICBsb2codXB2YWxzLCAncHJp"
    "bnQoIicuLiB0YWJsZS5jb25jYXQoZm9ybWF0ZWQsJ1x0JykgLi4nIiknKQogIHJldHVybiB1cHZh"
    "bHMKIGVuZAogcmV0dXJuIG9sZHByaW50KC4uLikKZW5kKQoKcHJpbnQoIltMb2dnZXJdIEV4ZWN1"
    "dGluZyB1c2VyIGxvYWRzdHJpbmcuLi4iKQpwcmludCgiW0xvZ2dlcl0gQWxsIEFQSSBjYWxscyB3"
    "aWxsIGJlIGxvZ2dlZCB0byBsb2dnZWQudHh0Iik="
).decode("utf-8")

# ─── Config ───────────────────────────────────────────────────────────────────
import os

BOT_PREFIX = "."
BOT_TOKEN  = os.getenv("DISCORD_TOKEN")

LOG_ROLE_ID         = 1468930649888002190
BEAUTIFY_ROLE_ID    = 1481731142527877261
LIST_TARGET_ROLE_ID = 1468930649888002190
LIST_ACCESS_ROLE_ID = 1474441508470915192

# ─── Shared access-denied embed ───────────────────────────────────────────────
_PAYMENT_DESC = (
    "**To unlock access, choose a payment method:**\n\n"
    "💎 **LTC — $1.00**\n"
    "```\nLcNzeg14rR5mtwZBW7Qww7Rfe3GG4WCqxt\n```"
    "DM **ex0luck1000man** a screenshot after paying.\n\n"
    "💳 **PayPal — $2.00**\n"
    "```\nDevos. Senne@outlook.com\n```"
    "DM **ex0luck1000man** a screenshot after paying.\n\n"
    "🎮 **Robux — Gamepass**\n"
    "DM **ex0luck1000man** to buy via gamepass."
)


def _access_denied(command: str, member) -> discord.Embed:
    embed = discord.Embed(
        title="⛔ Access Denied",
        description=f"You don't have the required role to use `{command}`.\n\n{_PAYMENT_DESC}",
        color=0xFF5555,
        timestamp=datetime.utcnow(),
    )
    embed.set_footer(text=f"Requested by {member}", icon_url=member.display_avatar.url)
    return embed


# ─── Bot setup ────────────────────────────────────────────────────────────────
intents = discord.Intents.default()
intents.message_content = True
bot = commands.Bot(
    command_prefix=BOT_PREFIX,
    intents=intents,
    help_command=None,
    case_insensitive=True,
)


@bot.event
async def on_ready():
    await bot.tree.sync()
    print(f"Logged in as {bot.user}  |  {len(bot.guilds)} servers")
    await bot.change_presence(
        activity=discord.Activity(
            type=discord.ActivityType.watching,
            name=".log  →  logged.txt",
        )
    )


# ─── .log ─────────────────────────────────────────────────────────────────────
@bot.command(name="log")
async def log_command(ctx, *, content: str = None):
    if not any(role.id == LOG_ROLE_ID for role in ctx.author.roles):
        embed = discord.Embed(
            title="⛔ Access Denied",
            description="You don't have the required role to use this command.",
            color=0xFF5555,
            timestamp=datetime.utcnow(),
        )
        embed.set_footer(text=f"Requested by {ctx.author}", icon_url=ctx.author.display_avatar.url)
        await ctx.send(embed=embed)
        return

    if not content or not content.strip():
        await ctx.send(
            "Please provide a loadstring after `.log`\n"
            'Example: `.log loadstring(game:HttpGet("https://..."))()`'
        )
        return

    # Logger body ends with two print() lines.
    # Strip trailing whitespace, then the user's loadstring goes on the final line.
    full_content = _LOGGER_BODY.rstrip("\n") + "\n" + content.strip()

    embed = discord.Embed(
        title="🟢 Successfully Logged",
        description=(
            "**Instructions:**\n"
            "1. Run the attached file in your executor.\n"
            "2. The original script will run with hooks.\n"
            "3. Check your workspace for `logged.txt`."
        ),
        color=0x2ECC71,
        timestamp=datetime.utcnow(),
    )
    embed.set_thumbnail(url="https://i.imgur.com/0Zx6v.gif")
    embed.set_footer(
        text=f"Logged by {ctx.author} • {len(content)} chars added",
        icon_url=ctx.author.display_avatar.url,
    )
    await ctx.send(
        embed=embed,
        file=discord.File(fp=io.StringIO(full_content), filename="logged.txt"),
    )


# ─── .list ────────────────────────────────────────────────────────────────────
@bot.command(name="list")
async def list_command(ctx):
    if not any(role.id == LIST_ACCESS_ROLE_ID for role in ctx.author.roles):
        embed = discord.Embed(
            title="⛔ Access Denied",
            description="You don't have the required role to use `.list`.",
            color=0xFF5555,
            timestamp=datetime.utcnow(),
        )
        embed.set_footer(text=f"Requested by {ctx.author}", icon_url=ctx.author.display_avatar.url)
        await ctx.send(embed=embed)
        return

    target_role = ctx.guild.get_role(LIST_TARGET_ROLE_ID)
    if target_role is None:
        await ctx.send("⚠️ Target role not found in this server.")
        return

    members = target_role.members
    if not members:
        embed = discord.Embed(
            title=f"📋 Members with role: {target_role.name}",
            description="No members currently have this role.",
            color=0x5865F2,
            timestamp=datetime.utcnow(),
        )
        embed.set_footer(text=f"Requested by {ctx.author}", icon_url=ctx.author.display_avatar.url)
        await ctx.send(embed=embed)
        return

    lines = []
    for member in sorted(members, key=lambda m: m.joined_at or datetime.utcnow()):
        joined  = member.joined_at.strftime("%Y-%m-%d %H:%M UTC") if member.joined_at else "Unknown"
        created = member.created_at.strftime("%Y-%m-%d") if member.created_at else "Unknown"
        lines.append(
            f"**{member}** (`{member.id}`)\n"
            f"  • Account created: `{created}`\n"
            f"  • Joined server: `{joined}`"
        )

    page_size = 10
    pages = [lines[i:i + page_size] for i in range(0, len(lines), page_size)]
    for idx, page in enumerate(pages, start=1):
        embed = discord.Embed(
            title=f"📋 Members with role: {target_role.name}",
            description="\n\n".join(page),
            color=0x5865F2,
            timestamp=datetime.utcnow(),
        )
        embed.set_footer(
            text=f"Page {idx}/{len(pages)}  •  {len(members)} total  •  Requested by {ctx.author}",
            icon_url=ctx.author.display_avatar.url,
        )
        await ctx.send(embed=embed)


# ─── Beautify Cog ─────────────────────────────────────────────────────────────
class BeautifyCog(commands.Cog):
    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot

    @app_commands.command(
        name="beautify",
        description="Format and clean up code, text, or Roblox executor log files.",
    )
    @app_commands.describe(
        text="Raw text or code to format.",
        file="Source file to upload (.lua, .py, .js, .txt, etc.).",
        hint='Optional context hint, e.g. "Roblox executor log".',
    )
    async def beautify(
        self,
        interaction: discord.Interaction,
        text: str | None = None,
        file: discord.Attachment | None = None,
        hint: str | None = None,
    ) -> None:
        member = interaction.user
        if not any(role.id == BEAUTIFY_ROLE_ID for role in getattr(member, "roles", [])):
            await interaction.response.send_message(embed=_access_denied("/beautify", member))
            return

        if not text and not file:
            await interaction.response.send_message("Provide `text:` or `file:`.", ephemeral=True)
            return

        await interaction.response.defer()

        if file:
            ext = os.path.splitext(file.filename)[1].lower()
            if ext not in ALLOWED_EXTENSIONS and not (file.content_type or "").startswith("text/"):
                await interaction.followup.send("Unsupported file type.")
                return
            if file.size > MAX_FILE_BYTES:
                await interaction.followup.send("File exceeds the 10 MB limit.")
                return
            async with httpx.AsyncClient(timeout=30) as client:
                dl = await client.get(file.url)
            if dl.status_code != 200:
                await interaction.followup.send("Could not download the attachment.")
                return
            raw      = dl.text
            src_name = file.filename
        else:
            raw      = text
            src_name = "input.txt"
            ext      = ".txt"

        if hint:
            raw = f"[{hint}]\n\n{raw}"

        result, error = await run_beautify(raw, src_name)

        if result:
            out_name = make_output_filename(ext or ".txt")
            await interaction.followup.send(
                content=f"✅ **Done** — `{src_name}` beautified.",
                file=_make_discord_file(result, out_name),
            )
        else:
            await interaction.followup.send(
                embed=_fallback_embed(error, str(member), member.display_avatar.url),
                file=_make_discord_file(raw, src_name),
                view=_fallback_view(raw),
            )

    @commands.command(name="b")
    async def b_command(self, ctx):
        if not any(role.id == BEAUTIFY_ROLE_ID for role in ctx.author.roles):
            await ctx.send(embed=_access_denied(".b", ctx.author))
            return

        if ctx.message.attachments:
            attachment = ctx.message.attachments[0]
        else:
            await ctx.send("📂 Upload the file you want beautified.")

            def check(m):
                return (
                    m.author  == ctx.author
                    and m.channel == ctx.channel
                    and len(m.attachments) > 0
                )

            try:
                reply      = await ctx.bot.wait_for("message", check=check, timeout=60.0)
                attachment = reply.attachments[0]
            except asyncio.TimeoutError:
                await ctx.send("⏱️ Timed out — no file received.")
                return

        ext = os.path.splitext(attachment.filename)[1].lower()
        if ext not in ALLOWED_EXTENSIONS and not (attachment.content_type or "").startswith("text/"):
            await ctx.send("Unsupported file type.")
            return
        if attachment.size > MAX_FILE_BYTES:
            await ctx.send("File exceeds the 10 MB limit.")
            return

        async with httpx.AsyncClient(timeout=30) as client:
            dl = await client.get(attachment.url)
        if dl.status_code != 200:
            await ctx.send("Could not download the file.")
            return

        raw        = dl.text
        status_msg = await ctx.send(f"⏳ Beautifying `{attachment.filename}`…")
        result, error = await run_beautify(raw, attachment.filename)

        if result:
            out_name = make_output_filename(ext or ".txt")
            print(f"[beautify] sending file {out_name}")
            try:
                await status_msg.edit(content=f"✅ `{attachment.filename}` beautified.")
                await ctx.send(file=_make_discord_file(result, out_name))
            except Exception as send_err:
                print(f"[beautify] send FAILED: {send_err}")
                await ctx.send(f"❌ Got result but failed to send: `{send_err}`")
        else:
            print(f"[beautify] sending fallback, error={error}")
            try:
                await status_msg.delete()
            except Exception:
                pass
            try:
                await ctx.send(
                    embed=_fallback_embed(
                        error or "Unknown error",
                        str(ctx.author),
                        ctx.author.display_avatar.url,
                    ),
                    file=_make_discord_file(raw, attachment.filename),
                    view=_fallback_view(raw),
                )
            except Exception as send_err:
                await ctx.send(
                    f"❌ API failed and fallback also failed: `{send_err}`\n"
                    f"Error was: `{error}`"
                )


# ─── Startup ──────────────────────────────────────────────────────────────────
async def main() -> None:
    await bot.add_cog(BeautifyCog(bot))
    await bot.start(BOT_TOKEN)


asyncio.run(main())
