#!/usr/bin/env python3
"""
Sammy Ig Swipe UserBot - cookie login, multi-account (instagrapi only)

Works across instagrapi versions: every type, exception and call signature that
differs between releases is resolved at runtime, so an older build degrades
instead of crashing.

Sessions are stored automatically: the first login writes
ig_sessions/users/<uid>.json plus a .sid sidecar and every later run resumes
from it with no arguments at all. Saves are atomic and re-verified before use.

Entry point is app.py. With no PORT set it runs as a plain script; if the host
gives a PORT it also serves /health so platform port checks pass, and the WSGI
callable `app` makes `gunicorn app:app` work too.

PROXY - SET THIS
  Edit the PROXY constant near the top. Stored sessions get it applied BEFORE
  their first request, so a resume never goes out from the host IP. A proxy that
  fails its check is dropped for that account and it continues direct instead
  of dying. Fresh logins stay direct and pick the proxy up on success, then the
  inbox prime fires from the proxy.
  IG_PROXY overrides the constant. /proxy <url> swaps it at runtime, /proxy off
  clears it. Passwords are masked everywhere they are printed.

DM READS AND SOFT BLOCKS
  A 403 (or error_code 1404006) on the inbox is treated as a real event instead
  of being swallowed: reads back off 3s, 6s, 12s, 24s, 48s, 120s and log it
  once. The brake is SHARED between accounts, because one IP is what gets
  blocked - two accounts alternating just doubles the request rate against the
  same wall. The penalty clears by itself the moment a read works again.

  Device uuids are repaired after the session file is loaded, not before, and
  written into the settings dict so they survive. A session carrying
  eb_device_id=0 gets 403 on every direct endpoint.

COMMAND LATENCY
  Commands never queue behind a spam burst. They are picked up by a dedicated
  fast lane (CMD_POLL, its own worker pool) that bypasses the shared cooldown,
  the account send gate and the per-thread gate, and their acks are forced and
  sent before any target resolution runs. Command tasks also get their own
  burst semaphore so their first burst jumps the queue. Acks are never muted,
  not even in rapid mode.

LIVE LOGIN
  /login <sessionid>          add an account from chat, no restart
  /login <cookie json>        same, from a pasted cookie blob
  /pw <user> <password>       password login, scrapes a sessionid for you
  /code <code>                feed a 2FA or challenge code to a pending login
  /code <user> <code>         same when several logins are pending
  /cancel [user]              abort a pending login
  /logout [#|user]            drop an account from this run
  /logout hard [#|user]       drop it and delete its stored session
  /save                       force a session dump for every account
  The /login and /pw command messages are unsent once the flow finishes.

BIG TEXT MODE
  /big is self-driving: it starts spamming at once and keeps going until /stop.
  It never waits for the target to speak. Every EGO< becomes the target's name.
  Texts longer than BIG_MAX UTF-16 units are split on their / boundaries, and
  all chunks still leave in one gather at full burst speed. A new burst only
  starts when the previous one is fully out.

NAME SPAM (/nc) - UNSTOPPABLE
  /nc <name> <emoji[,emoji...]>  or  /nc <name> | <emoji,emoji>
  Rewrites the group title NC_RATE times per second (default 4) while the
  emoji cycles once per NC_EMOJI_SECS (default 1s). A zero-width pad flips on
  every write so consecutive titles always differ. Renames are issued without
  waiting on the previous one (NC_INFLIGHT cap), on a dedicated title pool.

  /nc runs until /stop. Nothing else kills it:
    /unlock          -> leaves it alone
    /namelock <name> -> retargets the running nc instead of fighting it
    /rename <name>   -> retargets the running nc
    write failures   -> retried forever, never disabled
    thread 404       -> keeps retrying
    writer crash     -> watchdog restarts it within 3s
  /nc again with new args reconfigures it in place, no gap.
  Only /stop, /stop all and an explicit /nc off end it. /leave and /nuke also
  end it because the group is gone.

BEATING AUTORESPONDERS
  Sends to a hot thread are capped by THREAD_SENDS so concurrent writes stop
  colliding in Instagram's backend. A failed send is retried RETRIES times with
  jittered backoff; the quote is dropped on the first failure and the thread is
  re-resolved on the second, so a stale quote or thread never loses a message.

REACTIONS
  Every reply the bot sends is reacted to with REACT_EMOJI (default 🤣) on that
  own message. Toggle per account with /react, change the emoji with
  /react <emoji>. Reactions run on their own worker pool with an in-flight cap,
  so they never slow a burst, and a failed reaction never breaks a send.

FAST CHATS
  Watched threads are read concurrently on a dedicated poll pool, and the read
  window per thread grows on its own: when a whole window comes back unseen it
  doubles and immediately refetches, so a spam war cannot outrun the bot. Each
  target's bursts are chained in order, so the oldest message is always answered
  first. Sweeps run off the hot path and never overlap themselves.

THREADS
  /swipe in a group            -> everyone in that group, replies stay in the group
  /swipe @user in a group      -> that member, replies stay in the group
  /swipe in a DM               -> the other party, replies stay in the DM
  /swipe @user in a DM         -> that user (falls back to their DM if not the partner)

  /swipe seeds from thread history: each target's newest message is hit at once.
  A target with no history in the thread (fresh DM, silent member) gets an
  immediate unquoted burst instead of being left waiting.

Commands, sent from any of your accounts (or an owner account):

  /swipe                             -> current thread, all participants except self
  /swipe @target                     -> DEFAULT_REPLIES quoted replies per message
  /swipe @target 5                   -> 5 quoted replies per message
  /swipe @target 5 1.0               -> 5 replies, plus continuous loop every 1.0s
  /swipe target1,target2             -> several targets at once
  /big @target [n] [gap]             -> endless big texts, name-substituted, till /stop
  /big                                -> same, current thread
  /swipt hello there to @target      -> that exact text as every reply
  /swipt hi to @a,@b 2 1.0           -> several targets, 2 each, looping
  /reply text 5 1.0                  -> send as a REPLY to the message you want hit
  /reply text 5                      -> same, no loop
  /reply text                        -> same, DEFAULT_REPLIES, no loop
  /reply text | 5 1.0                -> pipe form when the text ends in numbers
  /spam <text> [n]                   -> one-shot burst of text right now
  /rapid                             -> toggle rapid text mode for this account
  /rapid on | /rapid off             -> force it either way
  /react                             -> toggle reactions for this account
  /react on | /react off             -> force it either way
  /react <emoji>                     -> set the reaction emoji and turn it on
  /stop                              -> stop every swipe AND the nc in this thread
  /stop all                          -> stop everything, on every account
  /status                            -> list running swipes in this thread + backlog
  /accounts                          -> every account, state, task and send counts
  /as <username|#> /status           -> run a command on another account

Group control:

  /nc <name> <emoji>                 -> continuous title + emoji spam, 4x a second
  /nc off                            -> stop it (only /stop otherwise)
  /namelock [name] [secs]            -> lock the group title, fight renames
  /unlock | /namelock off            -> release the lock (nc keeps running)
  /rename <name>                     -> rename once (retargets nc if it runs)
  /kick @user[,@user]                -> remove members
  /add @user[,@user]                 -> add members
  /tagall [text]                     -> mention every member, chunked
  /leave                             -> leave the group
  /nuke                              -> stop swipes and leave

Lurking and forensics:

  /snipe [n]                         -> messages that vanished from this thread
  /seen                              -> mark the thread seen once
  /ghost on|off                      -> auto mark-seen, never reply
  /typing on|off                     -> typing indicator before every burst
  /inbox [n]                         -> recent threads with ids
  /dump                              -> thread summary (id, title, participants)
  /whois @user                       -> account info
  /ping  /diag  /stats  /uptime      -> health

Speed and limits:

  /speed <rps|max>                   -> set this account's send rate
  /sleep <sec> | /wake               -> pause an account / resume it

Proxy:

  /proxy                             -> show the current proxy
  /proxy <url>                       -> apply to every account now
  /proxy off                         -> clear all proxies

Owner management (global, persisted to ig_owners.json):

  /owner list
  /owner add alice,bob
  /owner del alice

Login (one session file per account, all supervised together):

  python app.py --sessionid 1234567%3Aabc...%3A12
  python app.py --cookies-file cookies.json
  python app.py --sessions-file sessions.txt
  python app.py --ask
  python app.py --user alice --password secret --verification 123456
  python app.py                        -> resume every stored session

SPEED
  TURBO=1 lifts every default: 40 in flight, 16 parallel bursts, 64-socket
  keep-alive pool, no library delay sleep. FAST=1 or --fast does the same for
  polling only: hot threads are re-read every HOT_POLL seconds in rotating
  batches, while full inbox sweeps run on their own slower clock.

RATE LIMITS
  Each account has its own limiter. A 429 halves it, a run of clean sends walks
  it back up. Every rate hit also pushes a shared cooldown gate so the other
  accounts back off too, honouring a retry hint when the API gives one, but the
  gate is capped so one hot thread cannot park the whole bot. After STRIKE_PAUSE
  consecutive strikes the account parks itself for PAUSE_SECONDS. Commands
  ignore the cooldown entirely.

RAPID TEXT MODE
  Toggled per account with /rapid, or RAPID=1 in the env. While on:
  BURST becomes RAPID_BURST, the reply count defaults to RAPID_REPLIES,
  staggers drop to zero, and burst acks stop. Command replies always send.

Env:
  PORT              health server port, enables web mode (default off)
  IG_PROXY          overrides the PROXY constant
  READ_BACKOFF      first inbox backoff, s          (default 3)
  READ_BACKOFF_MAX  backoff ceiling, s              (default 120)
  READ_FAIL_SOFT    failures before backing off     (default 2)
  CMD_POLL          command lane poll period, s    (default 0.03, quick 0.02)
  CMD_MSGS          messages read per command poll (default 4)
  CMD_THREADS       threads per command poll       (default 16)
  CMD_WORKERS       command lane threads           (default 4)
  PRIO_RPS          rate cap for command sends     (default 30)
  NC_RATE           title writes per second        (default 4)
  NC_EMOJI_SECS     seconds per emoji step         (default 1.0)
  NC_INFLIGHT       concurrent title writes        (default 2)
  BIG_REPLIES       big texts per burst            (default 4)
  BIG_INTERVAL      gap between big bursts, s      (default 0 = back to back)
  BIG_MAX           split big texts above N utf-16 units (default 800, 0 = off)
  RETRIES           send attempts before giving up (default 5)
  RETRY_BACKOFF     base backoff between attempts, s (default 0.8)
  THREAD_SENDS      concurrent sends per thread     (default 4)
  REACT             1 = react to own replies at start   (default 1)
  REACT_EMOJI       emoji used for the reaction         (default 🤣)
  REACT_WORKERS     reaction threads per account   (default 4)
  REACT_MAX_INFLIGHT reactions queued per account  (default 6)
  POOL              HTTP pool sockets per client   (default 64)
  SYNC_WORKERS      send threads per account       (default RAPID_BURST, max 64)
  POLL_WORKERS      read threads per account       (default 6, turbo 12)
  PARALLEL_BURSTS   bursts in flight per thread    (default 8, turbo 16)
  SEED_MSGS         history read when seeding      (default 30)
  RAPID             1 = start every account in rapid mode
  RAPID_BURST       sends in flight while rapid   (default 25, turbo 40)
  RAPID_REPLIES     default replies while rapid   (default 6)
  SESSION_SAVE      session autosave period, s    (default 30)
  AUTH_TIMEOUT      seconds to wait for a 2FA/challenge code (default 180)
  ACK               1 = send burst acks            (default 0)
  IG_SESSION_DIR    session dir                   (default ig_sessions)
  IG_SESSIONID      single sessionid, same as --sessionid
  IG_SESSIONIDS     comma separated sessionids
  IG_USER           username for a password login at startup
  IG_PASSWORD       password for that login
  IG_VERIFICATION   2FA code for that login, if it needs one
  IG_DELAY          library per-request sleep      (default 0 = off)
  MAX_RPS           start gate, msgs/second        (default 25, turbo 60)
  SLOW_FLOOR        lowest rps the limiter drops to (default 6)
  COOLDOWN_BASE     first shared cooldown, s       (default 2.5)
  COOLDOWN_MAX      cooldown ceiling, s            (default 45)
  STRIKE_PAUSE      strikes before an account parks (default 8)
  PAUSE_SECONDS     park duration, s               (default 45)
  BURST             sends in flight per account    (default 10, turbo 30)
  GLOBAL_RPS        msgs/second across all         (default 0 = off)
  DEFAULT_REPLIES   replies per message            (default 3)
  LOOP_INTERVAL     continuous mode period         (default 1.0)
  STAGGER           extra gap inside a burst        (default 0)
  POLL_INTERVAL     sweep poll period, seconds     (default 0.35, turbo 0.2)
  HOT_POLL          watched thread poll period     (default 0.15, turbo/fast 0.08)
  FULL_SWEEP        inbox sweep period, seconds    (default 3.0, turbo 1.5)
  POLL_THREADS      threads per sweep              (default 10, turbo 8)
  WATCH_BATCH       watched threads polled per tick (default 20, turbo 30)
  POLL_MSGS         messages read per swept thread (default 3)
  WATCH_MSGS        messages read per watched thread (default 20, turbo 30)
  WATCH_MAX         ceiling for the growing watch window (default 100)
  NAMELOCK_INTERVAL title check period, s          (default 2.0)
  SEND_ATTR         direct_send attribute          (default message_button)
  UNSEND_LOGIN      1 = unsend the /login and /pw command messages (default 1)
  MAX_ACCOUNTS      cap on live accounts           (default 20)
  PURGE_MAX         /purge ceiling                 (default 60)
  OWNERS            extra owners, usernames: "alice,bob"
  IG_OWNERS_FILE    owner store                    (default ig_owners.json)
  QUIET             1 = mute library request logs   (default 1)
  DEBUG             log every send + burst timing
"""

from __future__ import annotations

import os
import re
import sys
import json
import time
import random
import asyncio
import hashlib
import uuid
import logging
import signal
import tempfile
import functools
import threading
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import instagrapi
from instagrapi import Client
from instagrapi import types as ig_types
from instagrapi import exceptions as ig_exc

# =========================== EDIT THIS ======================================
# Attached to every stored session BEFORE its first request, and to every fresh
# login the moment it succeeds. Verified once; a dead proxy falls back to
# direct for that account. Leave "" for direct.
#   http://user:pass@host:port
#   socks5://host:port            (socks5://user:pass@host:port with auth)
PROXY = ""
# ============================================================================

BOT_NAME = "Sammy Ig Swipe UserBot"
BOT_TAG = "Sammy"
BOT_VER = "3.8"


class _Never(Exception):
    pass


def _sym(module, *names):
    for name in names:
        got = getattr(module, name, None)
        if got is not None:
            return got
    return _Never


DirectMessage = getattr(ig_types, "DirectMessage", None)
SendAttribution = getattr(ig_types, "SendAttribution", None)

LoginRequired = _sym(ig_exc, "LoginRequired")
ClientLoginRequired = _sym(ig_exc, "ClientLoginRequired")
ChallengeRequired = _sym(ig_exc, "ChallengeRequired")
ChallengeSelfieNeeded = _sym(ig_exc, "ChallengeSelfieNeeded")
TwoFactorRequired = _sym(ig_exc, "TwoFactorRequired")
RateLimitError = _sym(ig_exc, "RateLimitError")
PleaseWaitFewMinutes = _sym(ig_exc, "PleaseWaitFewMinutes")
DirectMessageNotFound = _sym(ig_exc, "DirectMessageNotFound")
ThreadNotFound = _sym(ig_exc, "ThreadNotFound", "DirectThreadNotFound")

VERSION = getattr(instagrapi, "__version__", "unknown")

PROXY = (os.getenv("IG_PROXY", "").strip() or PROXY.strip())

# ----------------------------- CONFIG ---------------------------------------
def _flag(name):
    return os.getenv(name, "").strip().lower() in ("1", "true", "yes", "on")


# Small-box defaults, applied only where the env is unset, so panel variables
# still win. 512 MB and a shared IP cannot take the stock rates.
_SMALL = {
    "POLL_INTERVAL": "1.0", "HOT_POLL": "0.4", "FULL_SWEEP": "12",
    "POLL_THREADS": "6", "POLL_WORKERS": "4", "WATCH_BATCH": "10",
    "WATCH_MSGS": "10", "WATCH_MAX": "60", "SEED_MSGS": "20",
    "BURST": "8", "RAPID_BURST": "15", "PARALLEL_BURSTS": "4",
    "SYNC_WORKERS": "8", "POOL": "24", "THREAD_SENDS": "3",
    "CMD_POLL": "0.1", "CMD_WORKERS": "3", "REACT_WORKERS": "2",
    "REACT_MAX_INFLIGHT": "4", "NC_RATE": "3", "MAX_ACCOUNTS": "4",
    "MAX_RPS": "10", "PRIO_RPS": "12",
}
for _k, _v in _SMALL.items():
    os.environ.setdefault(_k, _v)

TURBO = _flag("TURBO") or "--turbo" in sys.argv
FAST = _flag("FAST") or "--fast" in sys.argv
QUICK = TURBO or FAST

SESSION_DIR      = os.getenv("IG_SESSION_DIR", "ig_sessions")
USERS_DIR        = os.path.join(SESSION_DIR, "users")
IG_DELAY         = max(float(os.getenv("IG_DELAY", "0")), 0.0)
MAX_RPS          = max(float(os.getenv("MAX_RPS", "60" if TURBO else "25")), 0.2)
SLOW_FLOOR       = max(min(float(os.getenv("SLOW_FLOOR", "6")), MAX_RPS), 0.5)
COOLDOWN_BASE    = max(float(os.getenv("COOLDOWN_BASE", "2.5")), 1.0)
COOLDOWN_MAX     = max(float(os.getenv("COOLDOWN_MAX", "45")), COOLDOWN_BASE)
STRIKE_PAUSE     = min(max(int(os.getenv("STRIKE_PAUSE", "8")), 2), 40)
PAUSE_SECONDS    = max(float(os.getenv("PAUSE_SECONDS", "45")), 10.0)
AUTH_TIMEOUT     = min(max(float(os.getenv("AUTH_TIMEOUT", "180")), 30.0), 900.0)
BURST            = min(max(int(os.getenv("BURST", "30" if TURBO else "10")), 1), 60)
RAPID_BURST      = min(max(int(os.getenv("RAPID_BURST", "40" if TURBO else "25")), 1), 60)
RAPID_REPLIES    = min(max(int(os.getenv("RAPID_REPLIES", "6")), 1), 25)
GLOBAL_RPS       = max(float(os.getenv("GLOBAL_RPS", "0")), 0.0)
DEFAULT_REPLIES  = min(max(int(os.getenv("DEFAULT_REPLIES", "3")), 1), 25)
BIG_REPLIES      = min(max(int(os.getenv("BIG_REPLIES", "4")), 1), 25)
BIG_INTERVAL     = max(float(os.getenv("BIG_INTERVAL", "0")), 0.0)
BIG_MAX          = max(int(os.getenv("BIG_MAX", "800")), 0)
RETRIES          = min(max(int(os.getenv("RETRIES", "5")), 1), 10)
RETRY_BACKOFF    = max(float(os.getenv("RETRY_BACKOFF", "0.8")), 0.1)
THREAD_SENDS     = min(max(int(os.getenv("THREAD_SENDS", "4")), 1), 20)
DEFAULT_INTERVAL = float(os.getenv("LOOP_INTERVAL", "1.0"))
STAGGER          = max(float(os.getenv("STAGGER", "0")), 0.0)
POLL_INTERVAL    = max(float(os.getenv("POLL_INTERVAL", "0.2" if QUICK else "0.35")), 0.1)
HOT_POLL         = max(float(os.getenv("HOT_POLL", "0.08" if QUICK else "0.15")), 0.03)
FULL_SWEEP       = max(float(os.getenv("FULL_SWEEP", "1.5" if QUICK else "3.0")), POLL_INTERVAL)
POLL_THREADS     = min(max(int(os.getenv("POLL_THREADS", "8" if TURBO else "10")), 1), 40)
WATCH_BATCH      = min(max(int(os.getenv("WATCH_BATCH", "30" if QUICK else "20")), 1), 60)
POLL_MSGS        = min(max(int(os.getenv("POLL_MSGS", "3")), 1), 30)
WATCH_MSGS       = min(max(int(os.getenv("WATCH_MSGS", "30" if QUICK else "20")), 2), 100)
WATCH_MAX        = min(max(int(os.getenv("WATCH_MAX", "100")), WATCH_MSGS), 200)
SEED_MSGS        = min(max(int(os.getenv("SEED_MSGS", "30")), 1), 100)
NAMELOCK_INTERVAL= max(float(os.getenv("NAMELOCK_INTERVAL", "2.0")), 0.5)
SESSION_SAVE     = max(float(os.getenv("SESSION_SAVE", "30")), 5.0)
SEND_ATTR        = os.getenv("SEND_ATTR", "message_button")
ACK              = _flag("ACK")
RAPID_DEFAULT    = _flag("RAPID")
REACT_DEFAULT    = _flag("REACT") or "REACT" not in os.environ
REACT_EMOJI      = os.getenv("REACT_EMOJI", "\U0001F923") or "\U0001F923"
REACT_WORKERS    = min(max(int(os.getenv("REACT_WORKERS", "4")), 1), 16)
REACT_MAX_INFLIGHT = min(max(int(os.getenv("REACT_MAX_INFLIGHT", "6")), 1), 64)
UNSEND_LOGIN     = _flag("UNSEND_LOGIN") or "UNSEND_LOGIN" not in os.environ
MAX_ACCOUNTS     = min(max(int(os.getenv("MAX_ACCOUNTS", "20")), 1), 60)
PURGE_MAX        = min(max(int(os.getenv("PURGE_MAX", "60")), 1), 400)
TAG_CHUNK        = min(max(int(os.getenv("TAG_CHUNK", "10")), 1), 30)
MAX_PENDING      = 2000
SEEN_MAX         = 20000
TEXT_CACHE       = 2000
SNIPE_MAX        = 25
DEBUG            = _flag("DEBUG")
QUIET            = _flag("QUIET") or "QUIET" not in os.environ
OWNERS_FILE      = os.getenv("IG_OWNERS_FILE", "ig_owners.json")
RAPID_FILE       = os.getenv("IG_RAPID_FILE", "ig_rapid.json")
REACT_FILE       = os.getenv("IG_REACT_FILE", "ig_react.json")
FLAGS_FILE       = os.getenv("IG_FLAGS_FILE", "ig_flags.json")

READ_BACKOFF     = max(float(os.getenv("READ_BACKOFF", "3")), 1.0)
READ_BACKOFF_MAX = max(float(os.getenv("READ_BACKOFF_MAX", "120")), READ_BACKOFF)
READ_FAIL_SOFT   = min(max(int(os.getenv("READ_FAIL_SOFT", "2")), 1), 10)

POOL             = min(max(int(os.getenv("POOL", "64")), 8), 256)
POLL_WORKERS     = min(max(int(os.getenv("POLL_WORKERS", "12" if QUICK else "6")), 1), 24)
PARALLEL_BURSTS  = min(max(int(os.getenv("PARALLEL_BURSTS", "16" if TURBO else "8")), 1), 32)
SYNC_WORKERS     = min(max(int(os.getenv("SYNC_WORKERS", str(RAPID_BURST))), 1), 64)

# command lane: its own cadence, own workers, own rate cap
CMD_POLL         = max(float(os.getenv("CMD_POLL", "0.02" if QUICK else "0.03")), 0.01)
CMD_MSGS         = min(max(int(os.getenv("CMD_MSGS", "4")), 1), 20)
CMD_THREADS      = min(max(int(os.getenv("CMD_THREADS", "16")), 1), 40)
CMD_WORKERS      = min(max(int(os.getenv("CMD_WORKERS", "4")), 1), 16)
PRIO_RPS         = max(float(os.getenv("PRIO_RPS", "30")), 1.0)

# name spam
NC_RATE          = min(max(float(os.getenv("NC_RATE", "4")), 1.0), 20.0)
NC_EMOJI_SECS    = max(float(os.getenv("NC_EMOJI_SECS", "1.0")), 0.2)
NC_INFLIGHT      = min(max(int(os.getenv("NC_INFLIGHT", "2")), 1), 8)


def _attr():
    if SendAttribution is not None:
        try:
            return SendAttribution(SEND_ATTR)
        except Exception:
            return getattr(SendAttribution, "MESSAGE_BUTTON", SEND_ATTR)
    return SEND_ATTR


ATTR = _attr()

IGNORE_TYPES = {"action_log", "placeholder", "raven_media", "animated_media",
                "like", "reaction_log", "reaction"}

CHALLENGE_KINDS = {0: "email", 1: "sms", 2: "whatsapp", 3: "email/sms"}

REPLY_TEXTS = [
    "No bhai chal nikal madarchod",
    "try maa ke bhosde laat marke hurt kar dunga",
    "Ye dekh jadu se teri maa chod diya",
    "Yahi patak ke chod denge",
    "Chal nikal madarchod",
    "acha beta koi na me toh tujhe choduga",
    "Chup teri maa ka bhosda",
    "Chup teri maa ka bhosda",
]

NC_EMOJIS = ["🔥", "⚡", "💀", "🤣", "😈", "💥", "🚀", "🥶", "👑", "🩸", "🌀", "🪐"]

_SP = "　　　　　．　　　　　　．　　　　　　　．　．　　　　　．　　　　　．　　　　　．　　　　　．　　　　　．　　　　　．　　　　　．　　　　　．　　　　　　　．　　　　　　　　．　　　　　　　．　　　　　　．　　　"
_DASH = "　　　　　　　_　　　　　　　_　　　　　　　　　．　　　　　　　　　．　　　　　　　　．　　　　　　　　．　　　　　　．　　　　．　　　　．　　　．　　　　　　．　　　　　_　　　　　　　_　　　　　　　　　_　　　　　_／"
_ARR = "➠ ➙ "

BIG_TEXTS = [
    "EGO< की माँ चुद चुद के भाग रही है ❤️->🩷->🩶->🩵/" * 12,
    "EGO< /~ Tᗴᖇ𝗜 ᗰᗩᗩ K𝗜 ᑕᕼᑌ𝗧 ➶　　　➶　　　　　　　➶　　　　　　➶　　　　　➶　　　　　　　　　➤　➷　　　　　　　　➷　　　　 　　　➷　　　　　　➷　　　　　　　　　　　　　　➷➶　　　　　　　➶　　　　　　➶　　　　　➶　　　　　　　　　➤　➷　　　　　　　　➷　　　　 　　　➷　　　　　　➷　　　　　　　　　　　　　　➷　　　　➶　　　　　　➶　　　　　➶　　　　　　　　　➤　➷　　　　　　　　➷　　　　 　　　➷　　　　　　➷　　　　　　　　　　　　　　➷➶　　　　　　　➶　　　　　　➶　　　　　➶　　　　　　　　　➤　➷　　　　　　　　➷　　　　 　　　➷　　　　　　➷　　　　　　　　　　　　　　➷➶　　　　　　　➶　　　　　　➶　　　　　➶　　　　　　　　　➤　➷　　　　　　　　➷　　　　 　　　➷　　　　　　➷　　　　　　　　　　　　　　➷/🥶 EGO< /~ Tᗴᖇ𝗜 ᗰᗩᗩ K𝗜 ᑕᕼᑌ𝗧 ➶　　　　　　　➶　　　　　　➶　　　　　➶　　　　　　　　　➤　➷　　　　　　　　➷　　　　 　　　➷　　　　　　➷　　　　　　　　　　　　　　➷➶　　　　　　　➶　　　　　　➶　　　　　➶　　　　　　　　　➤　➷　　　　　　　　➷　　　　 　　　➷　　　　　　➷　　　　　　　　　　　　　　➷➶　　　　　　　➶　　　　　　➶　　　　　➶　　　　　　　　　➤　➷　　　　　　　　➷　　　　 　　　➷　　　　　　➷　　　　　　　　　　　　　　➷/😱 EGO< /~ Tᗴᖇ𝗜 ᗰᗩᗩ K𝗜 ᑕᕼᑌ𝗧 ➶　　　　　　　➶　　　　　　➶　　　　　➶　　　　　　　　　➤　➷　　　　　　　　➷　　　　 　　　➷　　　　　　➷　　　　　　　　　　　　　　➷➶　　　　　　　➶　　　　　　➶　　　　　➶　　　　　　　　　➤　➷　　　　　　　　➷　　　　 　　　➷　　　　　　➷　　　　　　　　　　　　　　➷ ➶　　　　　　　➶　　　　　　➶　　　　　➶　　　　　　　　　➤　➷　　　　　　　　➷　　　　 　　　➷　　　　　　➷　　　　　　　　　　　　　　➷➶　　　　　　　➶　　　　　　➶　　　　　➶　　　　　　　　　➤　➷　　　　　　　　➷　　　　 　　　➷　　　　　　➷　　　　　　　　　　　　　　➷➶　　　　　　　➶　　　　　　➶　　　　　➶　　　　　　　　　➤　➷　　　　　　　　➷　　　　 　　　➷　　　　　　➷　　　　　　　　　　　　　　➷/😡 EGO< /~ Tᗴᖇ𝗜 ᗰᗩᗩ K𝗜 ᑕᕼᑌ𝗧 ➶　　　　　　　➶　　　　　　➶　　　　　➶　　　　　　　　　➤　➷　　　　　　　　➷　　　　 　　　➷　　　　　　➷　　　　　　　　　　　　　　➷➶　　　　　　　➶　　　　　　➶　　　　　➶　　　　　　　　　➤　➷　　　　　　　　➷　　　　 　　　➷　　　　　　➷　　　　　　　　　　　　　　➷ ➶　　　　　　　➶　　　　　　➶　　　　　➶　　　　　　　　　➤　➷　　　　　　　　➷　　　　 　　　➷　　　　　　➷　　　　　　　　　　　　　　➷➶　　　　　　　➶　　　　　　➶　　　　　➶　　　　　　　　　➤　➷　　　　　　　　➷　　　　 　　　➷　　　　　　➷　　　　　　　　　　　　　　/🥵 EGO< /~ Tᗴᖇ𝗜 ᗰᗩᗩ K𝗜 ᑕᕼᑌ𝗧 ➶　　　　　　　➶　　　　　　➶　　　　　➶　　　　　　　　　➤　➷　　　　　　　　➷　　　　 　　　➷　　　　　　➷　　　　　　　　　　　　　　➷➶　　　　　　　➶　　　　　　➶　　　　　➶　　　　　　　　　➤　➷　　　　　　　　➷　　　　 　　　➷　　　　　　➷　　　　　　　　　　　　　　➷➶　　　　　　　➶　　　　　　➶　　　　　➶　　　　　　　　　➤　➷　　　　　　　　➷　　　　 　　　➷　　　　　　➷　　　　　　　　　　　　　　➷/🥵",
    "EGO< ᴛᴇʀɪ ᴍᴀᴀ ᴍᴀ ßʜᴏsᴅᴀ ғᴀᴛ ɢᴀʏᴀ" + _DASH * 9,
    "💙 𓂃𓈒ㅤㅤㅤㅤㅤㅤㅤㅤㅤㅤㅤㅤㅤㅤㅤㅤㅤㅤㅤㅤㅤㅤㅤㅤ　　　　 ㅤㅤㅤ ㅤㅤ ㅤ→EGO< 𝗞𝗨𝗧𝗧𝗜𝗬𝗔 𝗦𝗣𝗔𝗠𝗠𝗘𝗥 𝗕𝗔𝗡𝗘𝗚𝗔??" * 14,
    "EGO< ᘜᑌᒪᗩᗰ ᗩᗯՏ ᑌՏᗴᖇ ᑕᕼᗩᒪ ᑕᕼᑌᗪ Kᗴ ᗪIKᕼᗩ " + "- " * 120 + "/🥵 EGO< ᘜᑌᒪᗩᗰ ᗩᗯՏ ᑌՏᗴᖇ ᑕᕼᗩᒪ ᑕᕼᑌᗪ Kᗴ ᗪIKᕼᗩ " + "- " * 120 + "/😭 EGO< ᘜᑌᒪᗩᗰ ᗩᗯՏ ᑌՏᗴᖇ ᑕᕼᗩᒪ ᑕᕼᑌᗪ Kᗴ ᗪIKᕼᗩ " + "- " * 120 + "/🥰 EGO< ᘜᑌᒪᗩᗰ ᗩᗯՏ ᑌՏᗴᖇ ᑕᕼᗩᒪ ᑕᕼᑌᗪ Kᗴ ᗪIKᕼᗩ " + "- " * 120 + "/🫠 EGO< ᘜᑌᒪᗩᗰ ᗩᗯՏ ᑌՏᗴᖇ ᑕᕼᗩᒪ ᑕᕼᑌᗪ Kᗴ ᗪIKᕼᗩ " + "- " * 120 + "/😂 EGO< ᘜᑌᒪᗩᗰ ᗩᗯՏ ᑌՏᗴᖇ ᑕᕼᗩᒪ ᑕᕼᑌᗪ Kᗴ ᗪIKᕼᗩ " + "- " * 120 + "/😋 EGO< ᘜᑌᒪᗩᗰ ᗩᗯՏ ᑌՏᗴᖇ ᑕᕼᗩᒪ ᑕᕼᑌᗪ Kᗴ ᗪIKᕼᗩ " + "- " * 120 + "/🐥 ",
    "EGO< ᴋɪ ᴍᴀᴀ sɪʀғ 150ʀs ᴍᴇ ᴀᴀᴏ ᴀᴜʀ ᴄʜᴏᴅ ᴋᴇ ᴊᴀᴏ ❤️‍🔥/- " + " _ " * 200 + "EGO< ᴋɪ ᴍᴀᴀ sɪʀғ 150ʀs ᴍᴇ ᴀᴀᴏ ᴀᴜʀ ᴄʜᴏᴅ ᴋᴇ ᴊᴀᴏ ❤️‍🔥/- " + " _ " * 200 + "EGO< ᴋɪ ᴍᴀᴀ sɪʀғ 150ʀs ᴍᴇ ᴀᴀᴏ ᴀᴜʀ ᴄʜᴏᴅ ᴋᴇ ᴊᴀᴏ ❤️‍🔥/- " + " _ " * 200,
    "CHIDIYA CHADI PED PE USNE DIYA MOOT ( EGO< ) TUM SAB KI MAA KI CHUT " + _ARR * 90 + "CHIDIYA CHADI PED PE USNE DIYA MOOT ( EGO< ) TUM SAB KI MAA KI CHUT",
    "EGO< ᴋɪ ᴍᴀᴀ ᴄʜᴏᴅ ᴋᴇ ʙʜᴀɢᴇ ᵗʸˢᴏɴ ᵖᵃᵖᵃ " + _DASH * 3 + "💔 EGO< ᴋɪ ᴍᴀᴀ ᴄʜᴏᴅ ᴋᴇ ʙʜᴀɢᴇ ᵗʸˢᴏɴ ᴘᵃᴘᴀ " + _DASH * 3 + "❤️ EGO< ᴋɪ ᴍᴀᴀ ᴄʜᴏᴅ ᴋᴇ ʙʜᴀɢᴇ ᵗʸˢᴏɴ ᴘᵃᴘᴀ " + _DASH * 3 + "🧡 EGO< ᴋɪ ᴍᴀᴀ ᴄʜᴏᴅ ᴋᴇ ʙʜᴀɢᴇ ᵗʸˢᴏɴ ᴘᵃᴘᴀ " + _DASH * 3 + "💙 EGO< ᴋɪ ᴍᴀᴀ ᴄʜᴏᴅ ᴋᴇ ʙʜᴀɢᴇ ᵗʸˢᴏɴ ᴘᵃᴘᴀ " + _DASH * 3 + "🤍",
    "❶:- EGO< ᴋɪ ᴍᴀᴀ ᴄʜᴜᴅ ɢᴀɪ 🚀🧡࿐ㅤㅤㅤㅤㅤㅤㅤㅤㅤㅤㅤㅤㅤㅤㅤㅤㅤㅤㅤㅤㅤㅤㅤㅤ　　　　 ㅤㅤㅤ ㅤㅤ ㅤ→❷:- EGO< ᴋᴜᴛᴛɪʏᴀ ᴋᴀ ʟᴀᴅᴋᴀ ʙʜᴀɢ ᴋʏᴜ ʀᴀʜᴀ?🤣☝️࿐ㅤㅤㅤㅤㅤㅤㅤㅤㅤㅤㅤㅤㅤㅤㅤㅤㅤㅤㅤㅤㅤㅤㅤㅤ　　　　 ㅤㅤㅤ ㅤㅤ ㅤ→❸:- ʀᴏᴀᴅ ᴅɪᴋʜɪ ᴋʜᴏᴅ ᴅɪ EGO< ᴋɪ ᗰᗩᗩ ᴅɪᴋʜɪ ᴄʜᴏᴅ ᴅɪ!!🥶🌸࿐ㅤㅤㅤㅤㅤㅤㅤㅤㅤㅤㅤㅤㅤㅤㅤㅤㅤㅤㅤㅤㅤㅤㅤㅤ　　　　 ㅤㅤㅤ ㅤㅤ ㅤ→❹:- 2ʀs ᴋɪ ʀᴅᴘ ʙᴀɴᴀ ᴋᴇ sᴘᴀᴍᴍᴇʀ ʙᴀɴᴇɢᴀ ᴋᴜᴛᴛɪʏᴀ ᴋᴇ ʟᴀᴅᴋᴇ?😳🖤࿐ㅤㅤㅤㅤㅤㅤㅤㅤㅤㅤㅤㅤㅤㅤㅤㅤㅤㅤㅤㅤㅤㅤㅤㅤ　　　　 ㅤㅤㅤ ㅤㅤ ㅤ→❺:- ʙʜᴀɢᴀ ʙʜᴀɢᴀ EGO< ʟᴀɴɢᴅᴀ ɢᴀɴᴅ ᴜᴛʜᴀ ᴋᴇ ʙʜᴀɢᴀ!😂🕸️࿐ㅤㅤㅤㅤㅤㅤㅤㅤㅤㅤㅤㅤㅤㅤㅤㅤㅤㅤㅤㅤㅤㅤㅤㅤ　　　　 ㅤㅤㅤ ㅤㅤ ㅤ❻:- ᴄʜᴀʟ EGO< ᴛᴇʀɪ ᴍᴀᴀ ᴍᴀ ßʜᴏsᴅᴀ ᴋᴀᴛᴜ....¡🦍࿐ㅤㅤㅤㅤㅤㅤㅤㅤㅤㅤㅤㅤㅤㅤㅤㅤㅤㅤㅤㅤㅤㅤㅤㅤ　　　　 ㅤㅤㅤ ㅤㅤ ㅤ→❼:- ᴄʜɪɴᴀʟ ᴋᴀ ʟᴀᴅᴋᴀ EGO<  sᴘᴀᴍᴍᴇʀ ʙᴀɴᴇ ᴀᴀʏᴀ ᴛʜᴀ ᴋᴜᴛᴛᴀ ʙᴀɴ ᴋᴇ ʙʜᴀɢᴀ!🦮👣࿐ㅤㅤㅤㅤㅤㅤㅤㅤㅤㅤㅤㅤㅤㅤㅤㅤㅤㅤㅤㅤㅤㅤㅤㅤ　　　　 ㅤㅤㅤ ㅤㅤ ㅤ→❽:- ᴄʜᴀʀ ᴄʜᴀᴠɴɪ ᴋʜᴏᴅᴇ ᴘᴇ EGO< ᴋɪ ᴍᴀᴀ ʟᴀᴠᴅᴇ ᴘᴇ!🍆💦࿐ㅤㅤㅤㅤㅤㅤㅤㅤㅤㅤㅤㅤㅤㅤㅤㅤㅤㅤㅤㅤㅤㅤㅤㅤ　　　　 ㅤㅤㅤ ㅤㅤ ㅤ→❾:- EGO< ᴋᴜᴛᴛɪʏᴀ ʙʜᴀɢ ᴋʏᴜ ʀᴀʜᴀ ?😝࿐ㅤㅤㅤㅤㅤㅤㅤㅤㅤㅤㅤㅤㅤㅤㅤㅤㅤㅤㅤㅤㅤㅤㅤㅤ　　　　 ㅤㅤㅤ ㅤㅤ ㅤ→❿:- EGO< ᴋɪ ᴍᴀᴀ ᴋᴀ ʀᴀᴘᴇ ᴋᴀʀ ᴋᴇ ʙʜᴀɢᴇ ᵗʸˢᴏɴ ᵖᵃᵖᵃ!!😎💋",
    "EGO< 𝐂𝐇𝐀𝐋 𝐆𝐔𝐋𝐀𝐌 𝐓𝐌𝐊𝐂⚠️" + _SP * 5,
    "EGO< 𝐂𝐇𝐔𝐃 𝐊𝐄 𝐁𝐇𝐀𝐆𝐍𝐀 𝐌𝐀𝐓 💋/" + _DASH * 7,
    "EGO< 𝐆𝐀𝐑𝐄𝐄𝐁 𝐊𝐄 𝐁𝐀𝐂𝐇𝐄 𝐁𝐇𝐀𝐆 𝐌𝐀𝐓" + (_DASH + "🤣") * 10,
    "EGO< 𝐂𝐇𝐀𝐋 𝐓𝐀𝐓𝐓𝐄 𝐓𝐄𝐑𝐈 𝐌𝐀𝐀 𝐂𝐇𝐎𝐃𝐔" + (_DASH + "🧌") * 8,
    "EGO< की माँ रंडी ->-ᥬ🥰᭄ " + _SP * 7,
    "EGO< की माँ चुद गयी ->-ᥬ😭᭄ " + _SP * 7,
    "EGO< की छिनाल की बेटी है ->-ᥬ🥶᭄ " + _SP * 7,
    "भिखारी का लड़का EGO< चुद गया ->-ᥬ😱᭄ " + _SP * 7,
    "EGO< की बहन चुद के भाग गयी ->-ᥬ🥳᭄ " + _SP * 7,
    "EGO< का बाप सब्जी बेचने वाला है ->-ᥬ🤬᭄ " + _SP * 7,
]

RATE_EXC  = (RateLimitError, PleaseWaitFewMinutes)
LOGIN_EXC = (LoginRequired, ClientLoginRequired)

logging.basicConfig(level=logging.INFO,
                    format="%(asctime)s [%(name)s %(levelname)s] - %(message)s")
NOISY = ("instagrapi", "urllib3", "graphql_request")
log = logging.getLogger("igswipe")


def mute_noisy():
    names = set(NOISY)
    for name in list(logging.Logger.manager.loggerDict):
        if name.startswith("instagrapi"):
            names.add(name)
    level = logging.DEBUG if DEBUG else (logging.WARNING if QUIET else logging.INFO)
    for name in names:
        logging.getLogger(name).setLevel(level)
    logging.getLogger("asyncio").setLevel(logging.WARNING)


mute_noisy()

STOP = None
global_limiter = None
COOLDOWN = None
LOOP = None
START_TS = time.time()
_BLANK = object()          # placeholder seed: no quote, plain send
PENDING: dict[str, "PendingAuth"] = {}


def mask_proxy(url: str) -> str:
    if not url:
        return "off"
    return re.sub(r"(?<=:)[^:@/]+(?=@)", "***", url, count=1)


# ----------------------------- JSON IO --------------------------------------
def norm_name(raw: str) -> str:
    return re.sub(r"[^a-z0-9._]", "", (raw or "").strip().lower().lstrip("@"))


def _read_json(path, fallback):
    try:
        with open(path, "r", encoding="utf-8") as fh:
            return json.load(fh)
    except FileNotFoundError:
        return fallback
    except Exception as e:
        log.warning("could not read %s: %s", path, e)
        return fallback


def _atomic(path, writer, mode):
    folder = os.path.dirname(path) or "."
    os.makedirs(folder, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=folder, prefix=".tmp-", suffix="." + mode)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            writer(fh)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    except Exception:
        try:
            os.unlink(tmp)
        except Exception:
            pass
        raise


def atomic_write_json(path, data):
    _atomic(path, lambda fh: json.dump(data, fh, indent=2, ensure_ascii=False), "json")


def atomic_write_text(path, text):
    _atomic(path, lambda fh: fh.write(text), "txt")


def _write_json(path, data):
    try:
        atomic_write_json(path, data)
    except Exception as e:
        log.warning("could not write %s: %s", path, e)


# ----------------------------- OWNERS ---------------------------------------
def _load_owners() -> set[str]:
    out = {norm_name(x) for x in re.split(r"[,;\s]+", os.getenv("OWNERS", ""))}
    out = {o for o in out if o}
    for item in _read_json(OWNERS_FILE, []):
        n = norm_name(str(item))
        if n:
            out.add(n)
    return out


OWNERS: set[str] = _load_owners()

RAPID_STATE: dict[str, bool] = {
    norm_name(k): bool(v) for k, v in (_read_json(RAPID_FILE, {}) or {}).items()
}

REACT_STATE: dict[str, dict] = {}
for _k, _v in (_read_json(REACT_FILE, {}) or {}).items():
    _n = norm_name(_k)
    if not _n:
        continue
    if isinstance(_v, dict):
        REACT_STATE[_n] = {"on": bool(_v.get("on", True)),
                           "emoji": str(_v.get("emoji") or REACT_EMOJI)}
    else:
        REACT_STATE[_n] = {"on": bool(_v), "emoji": REACT_EMOJI}

FLAGS: dict[str, dict] = {}
for _k, _v in (_read_json(FLAGS_FILE, {}) or {}).items():
    _n = norm_name(_k)
    if _n and isinstance(_v, dict):
        FLAGS[_n] = {"typing": bool(_v.get("typing")), "ghost": bool(_v.get("ghost"))}


def save_rapid():
    _write_json(RAPID_FILE, RAPID_STATE)


def save_react():
    _write_json(REACT_FILE, REACT_STATE)


def save_flags():
    _write_json(FLAGS_FILE, FLAGS)


def save_owners():
    _write_json(OWNERS_FILE, sorted(OWNERS))


# ----------------------------- SESSION STORE --------------------------------
class SessionStore:
    def __init__(self, root: str):
        self.root = root
        self.users = os.path.join(root, "users")

    def prepare(self):
        os.makedirs(self.users, exist_ok=True)

    def slot(self, viewer_id: str) -> str:
        return os.path.join(self.users, f"{viewer_id}.json")

    @staticmethod
    def sidecar(slot_path: str) -> str:
        return slot_path + ".sid"

    def legacy_slot(self, index: int) -> str:
        os.makedirs(self.root, exist_ok=True)
        return os.path.join(self.root, f"acct_{index + 1}.json")

    @staticmethod
    def owner_id(path: str) -> str:
        data = _read_json(path, None)
        if not isinstance(data, dict):
            return ""
        for src in ((data.get("authorization_data") or {}),
                    (data.get("cookies") or {})):
            if isinstance(src, dict) and src.get("ds_user_id"):
                return str(src["ds_user_id"])
        return ""

    def candidates(self) -> list[str]:
        found: list[str] = []
        if os.path.isdir(self.users):
            found += [os.path.join(self.users, f) for f in sorted(os.listdir(self.users))
                      if f.endswith(".json") and not f.startswith(".")]
        if os.path.isdir(self.root):
            found += [os.path.join(self.root, f) for f in sorted(os.listdir(self.root))
                      if f.startswith("acct_") and f.endswith(".json")]

        seen, uniq = set(), []
        for path in found:
            uid = self.owner_id(path)
            key = uid or path
            if key in seen:
                log.info("dropping duplicate session %s", os.path.basename(path))
                continue
            seen.add(key)
            uniq.append(path)
        return uniq

    def adopt(self, old: str, viewer_id: str) -> str:
        new = self.slot(viewer_id)
        if os.path.abspath(old) != os.path.abspath(new):
            for stale in (old, self.sidecar(old)):
                if os.path.exists(stale):
                    try:
                        os.unlink(stale)
                    except Exception as e:
                        log.debug("could not drop old slot %s: %s", stale, e)
        return new

    def forget(self, viewer_id: str):
        for path in (self.slot(viewer_id), self.sidecar(self.slot(viewer_id)),
                     self.slot(viewer_id) + ".bak"):
            if os.path.exists(path):
                try:
                    os.unlink(path)
                except Exception as e:
                    log.debug("could not delete %s: %s", path, e)


STORE = SessionStore(SESSION_DIR)


# ----------------------------- TRANSPORT ------------------------------------
def tune_transport(client):
    try:
        from requests.adapters import HTTPAdapter
    except Exception:
        return
    for holder in ("private", "public"):
        session = getattr(getattr(client, holder, None), "requests", None)
        if session is None:
            continue
        try:
            adapter = HTTPAdapter(pool_connections=POOL, pool_maxsize=POOL,
                                  max_retries=0, pool_block=False)
            session.mount("https://", adapter)
            session.mount("http://", adapter)
        except Exception as e:
            log.debug("transport tune failed: %s", e)


# ----------------------------- CONCURRENCY ----------------------------------
class Gate:
    def __init__(self, limit: int):
        self.limit = max(int(limit), 1)
        self.active = 0
        self.waiters: deque = deque()

    def _release(self):
        while self.waiters and self.active < self.limit:
            fut = self.waiters.popleft()
            if not fut.done():
                fut.set_result(True)

    def set_limit(self, limit: int):
        self.limit = max(int(limit), 1)
        self._release()

    async def __aenter__(self):
        while self.active >= self.limit:
            fut = asyncio.get_running_loop().create_future()
            self.waiters.append(fut)
            try:
                await fut
            except BaseException:
                try:
                    self.waiters.remove(fut)
                except ValueError:
                    pass
                raise
        self.active += 1

    async def __aexit__(self, *_):
        self.active = max(self.active - 1, 0)
        self._release()


class RateLimiter:
    """Adaptive: slow() on a rate hit, recover() on clean runs."""

    def __init__(self, rps: float):
        self.base = max(float(rps), 0.2)
        self.rps = self.base
        self.min_gap = 1.0 / self.rps
        self.lock = asyncio.Lock()
        self.next_at = 0.0

    def set_rps(self, rps: float):
        self.rps = min(max(float(rps), 0.5), 400.0)
        self.min_gap = 1.0 / self.rps

    def slow(self):
        self.set_rps(max(self.rps * 0.7, SLOW_FLOOR))

    def recover(self):
        if self.rps < self.base:
            self.set_rps(min(self.rps * 1.25 + 0.5, self.base))

    async def acquire(self):
        async with self.lock:
            wait = self.next_at - time.monotonic()
            if wait > 0:
                await asyncio.sleep(wait)
            self.next_at = time.monotonic() + self.min_gap


class Cooldown:
    """Shared brake: one 429 parks every account for a moment, but capped so a
    single hot thread can never park the whole bot for minutes."""

    def __init__(self):
        self.until = 0.0
        self.strikes = 0

    def bump(self, seconds: float):
        span = min(max(seconds, COOLDOWN_BASE), COOLDOWN_MAX)
        self.until = max(self.until, time.monotonic() + span)
        self.strikes += 1

    def ok(self):
        self.strikes = max(self.strikes - 1, 0)

    def remain(self) -> float:
        return max(self.until - time.monotonic(), 0.0)

    async def wait(self):
        while True:
            remain = self.until - time.monotonic()
            if remain <= 0:
                return
            await asyncio.sleep(min(remain, 1.0))


class ReadBrake:
    """Shared inbox brake. One IP gets blocked, not one account, so both
    accounts must back off together or they just double the load on a wall."""

    def __init__(self):
        self.fails = 0
        self.penalty = 0.0
        self.last = ""
        self.told = False

    def note(self, ok: bool, err: str = ""):
        if ok:
            if self.penalty:
                log.info("inbox reads recovered, backoff cleared")
            self.fails = 0
            self.penalty = 0.0
            self.last = ""
            self.told = False
            return
        self.fails += 1
        if err:
            self.last = err[:160]
        if self.fails == READ_FAIL_SOFT:
            log.warning("inbox failing (%s) - backing off", err[:120])
        if self.fails >= READ_FAIL_SOFT:
            step = self.fails - READ_FAIL_SOFT
            self.penalty = min(READ_BACKOFF * (2 ** step), READ_BACKOFF_MAX)
        if self.fails == 8 and not self.told:
            self.told = True
            log.warning("inbox still blocked after 8 tries - this is the IP, "
                        "not the code. Set a working proxy.")

    def reset(self):
        self.fails = 0
        self.penalty = 0.0
        self.told = False


READ = ReadBrake()


def retry_hint(text: str) -> float:
    m = re.search(r"(?:retry|wait|again|after)[^\d]{0,14}(\d{1,4})", text or "", re.I)
    return float(m.group(1)) if m else 0.0


def is_block_err(e) -> bool:
    """Instagram's DM soft-block: 403, error_code 1404006, generic text."""
    s = f"{type(e).__name__}: {e}".lower()
    return ("1404006" in s or "403" in s or "forbidden" in s
            or "something went wrong" in s or "checkpoint" in s)


def ensure_ids(client):
    """Repair empty device uuids. Must run AFTER load_settings, and it writes
    into the settings dict so the repair survives a later save. A session
    carrying eb_device_id=0 gets 403 on every direct endpoint."""
    try:
        from instagrapi.utils import generate_uuid
    except Exception:
        def generate_uuid():
            return str(uuid.uuid4())

    uuids = client.settings.get("uuids")
    if not isinstance(uuids, dict):
        uuids = {}
        client.settings["uuids"] = uuids

    for key in ("uuid", "device_id", "phone_id", "ad_id", "android_device_id",
                "client_session_id", "advertising_id"):
        cur = uuids.get(key) or getattr(client, key, "")
        if cur and str(cur) != "0":
            continue
        val = generate_uuid()
        uuids[key] = val
        try:
            setattr(client, key, val)
        except Exception:
            pass

    try:
        client.set_uuids(uuids)
    except Exception:
        pass


# ----------------------------- PENDING AUTH ---------------------------------
@dataclass(eq=False)
class PendingAuth:
    """A password login waiting for a 2FA or challenge code from chat."""
    username: str
    password: str
    acct: object
    thread_id: int
    msg_id: str = ""
    kind: str = "2fa"          # 2fa | challenge
    tfid: str = ""
    choice: str = ""
    code: str = ""
    done: bool = False
    cond: threading.Condition = field(default_factory=threading.Condition)

    def ask(self, timeout: float, prompt: str = "") -> str:
        if prompt:
            notify(self, prompt)
        end = time.monotonic() + timeout
        with self.cond:
            while not self.code and not self.done:
                left = end - time.monotonic()
                if left <= 0:
                    return ""
                self.cond.wait(min(left, 1.0))
            return self.code

    def supply(self, code: str):
        with self.cond:
            self.code = code
            self.cond.notify_all()

    def cancel(self):
        with self.cond:
            self.done = True
            self.cond.notify_all()


def notify(pend: PendingAuth, text: str):
    if LOOP is None:
        return
    try:
        asyncio.run_coroutine_threadsafe(
            say(pend.acct, pend.thread_id, text), LOOP)
    except Exception as e:
        log.debug("notify failed: %s", e)


def challenge_handler(pend: PendingAuth):
    def handler(username, choice):
        pend.kind = "challenge"
        pend.choice = CHALLENGE_KINDS.get(choice, str(choice))
        return pend.ask(
            AUTH_TIMEOUT,
            f"challenge for @{username}: code via {pend.choice} - "
            f"/code <code> within {int(AUTH_TIMEOUT)}s")
    return handler


# ----------------------------- HELPERS --------------------------------------
@dataclass
class Quote:
    id: str
    client_context: str = ""
    user_id: str = ""

    @classmethod
    def of(cls, msg) -> "Quote":
        return cls(
            id=str(getattr(msg, "id", "") or ""),
            client_context=str(getattr(msg, "client_context", "") or ""),
            user_id=str(getattr(msg, "user_id", "") or ""),
        )

    @property
    def usable(self) -> bool:
        return bool(self.id and self.client_context and DirectMessage is not None)

    def build(self):
        if not self.usable:
            return None
        try:
            return DirectMessage(
                id=self.id, user_id=self.user_id, timestamp=datetime.now(),
                item_type="text", text="", client_context=self.client_context,
            )
        except Exception as e:
            log.debug("quote build failed: %s", e)
            return None


def msg_text(msg) -> str:
    try:
        if msg.text:
            return msg.text
        if msg.link is not None and getattr(msg.link, "text", None):
            return msg.link.text
        if msg.media_share is not None and getattr(msg.media_share, "caption_text", None):
            return msg.media_share.caption_text
        if msg.clip is not None and getattr(msg.clip, "caption_text", None):
            return msg.clip.caption_text
    except Exception:
        pass
    return ""


def item_type(msg) -> str:
    return (getattr(msg, "item_type", None) or "text")


def clean_token(tok: str) -> str:
    return tok.strip().lower().lstrip("@").rstrip(",")


def render_big(template: str, name: str) -> str:
    who = (name or "").strip().lstrip("@")
    return template.replace("EGO<", who.upper() if who else "EGO")


def u16len(text: str) -> int:
    """Instagram counts UTF-16 units, not characters: emoji cost two."""
    return len(text.encode("utf-16-le")) // 2


def split_big(text: str, limit: int = BIG_MAX):
    """Split on the / boundaries the texts use, measured in UTF-16 units."""
    if not limit or u16len(text) <= limit:
        return [text]
    pieces, buf = [], ""
    for piece in re.split(r"(?<=/)", text):
        if buf and u16len(buf) + u16len(piece) > limit:
            pieces.append(buf)
            buf = ""
        buf += piece
    if buf:
        pieces.append(buf)

    out = []
    for chunk in pieces:
        while u16len(chunk) > limit:
            cut = limit
            while cut > 0 and u16len(chunk[:cut]) > limit:
                cut -= 1
            out.append(chunk[:cut])
            chunk = chunk[cut:]
        if chunk:
            out.append(chunk)
    return [p for p in out if p.strip()]


def is_emoji_tok(tok: str) -> bool:
    if not tok:
        return False
    return all(ord(c) > 0x2100 or c in "\ufe0f\u200d" for c in tok)


def emoji_list(raw: str) -> list[str]:
    out = []
    for tok in re.split(r"[,\s]+", raw or ""):
        tok = tok.strip()
        if tok and tok not in out:
            out.append(tok)
    return out or list(NC_EMOJIS)


def thread_id_of(payload):
    if payload is None:
        return None
    th = getattr(payload, "thread_id", None)
    if th:
        try:
            return int(th)
        except Exception:
            pass
    if isinstance(payload, dict):
        inner = payload.get("thread") or payload.get("payload") or {}
        if isinstance(inner, dict):
            tid = inner.get("thread_id") or inner.get("id")
            if tid:
                try:
                    return int(tid)
                except Exception:
                    pass
        tid = payload.get("thread_id")
        if tid:
            try:
                return int(tid)
            except Exception:
                pass
    return None


def participants(th) -> dict[str, str]:
    out = {}
    for u in (getattr(th, "users", None) or []):
        pk = getattr(u, "pk", None)
        if pk:
            out[str(pk)] = (getattr(u, "username", "") or "").lower()
    return out


def is_group(th) -> bool:
    flag = getattr(th, "is_group", None)
    if flag is not None:
        return bool(flag)
    return len(participants(th)) > 2


def title_of_thread(th) -> str:
    return str(getattr(th, "thread_title", None) or getattr(th, "title", "") or "")


def sid_from_blob(raw: str) -> str:
    raw = (raw or "").strip().strip('"\'')
    if not raw:
        return ""
    if raw[:1] in "{[":
        try:
            data = json.loads(raw)
        except Exception:
            data = None
        if isinstance(data, dict) and data.get("sessionid"):
            return str(data["sessionid"]).strip()
        if isinstance(data, list):
            for c in data:
                if isinstance(c, dict) and c.get("name") == "sessionid":
                    return str(c.get("value") or "").strip()
    m = re.search(r"sessionid[\"'\s:=]+([A-Za-z0-9%:_.\-]+)", raw, re.I)
    if m:
        return m.group(1).strip()
    tok = raw.split()[0] if raw.split() else ""
    tok = tok.strip().strip('"\'')
    if re.fullmatch(r"[A-Za-z0-9%:_.\-]{20,}", tok):
        return tok
    return ""


def watch(task):
    t = asyncio.create_task(task)
    t.add_done_callback(_task_done)
    return t


def _task_done(t):
    if t.cancelled():
        return
    err = t.exception()
    if err is not None:
        log.warning("background task failed: %s: %s", type(err).__name__, err)


SELF_IDS: set[str] = set()


def is_self(uid: str) -> bool:
    return uid in SELF_IDS or any(a.viewer_id == uid for a in ACCOUNTS)


# ----------------------------- SENDING --------------------------------------
async def send_one(acct, thread_id: int, uid: str, quote, text: str,
                   prio: bool = False) -> bool:
    """Retry hard. A hot thread fails for three different reasons, so each
    attempt degrades: keep the quote, then drop it, then re-resolve the
    thread, then keep retrying plain.

    prio=True is the command lane: no shared cooldown, no account gate, no
    per-thread gate, its own fast limiter and its own worker pool."""
    delay = RETRY_BACKOFF
    for attempt in range(RETRIES):
        if not prio:
            parked = acct.paused_until - time.monotonic()
            if parked > 0:
                await asyncio.sleep(min(parked, 5.0))
            await COOLDOWN.wait()
        try:
            if prio:
                await acct.prio_limiter.acquire()
                sent = await acct.send_prio(thread_id, quote, text)
            else:
                await acct.limiter.acquire()
                async with acct.thread_gate(thread_id):
                    async with acct.gate:
                        sent = await acct.send(thread_id, quote, text)
            acct.sent += 1
            acct.note_success()
            if DEBUG:
                log.info("%s sent thread=%s quoted=%s prio=%s len=%d",
                         acct.tag, thread_id, quote is not None, prio, u16len(text))
            if acct.react:
                acct.react_later(thread_id, sent)
            return True
        except RATE_EXC as e:
            wait = max(delay, 3.0) * (attempt + 1)
            hint = retry_hint(str(e))
            if hint:
                wait = max(wait, hint)
            acct.limiter.slow()
            acct.prio_limiter.slow()
            acct.strike(f"rate limited: {e}")
            COOLDOWN.bump(max(wait, COOLDOWN_BASE * min(acct.strikes, 4)))
            log.warning("%s rate limited - %.1fs (rps %.1f, cooldown %.1fs)",
                        acct.tag, wait, acct.limiter.rps, COOLDOWN.remain())
            await asyncio.sleep(wait * random.uniform(0.9, 1.3))
        except LOGIN_EXC:
            log.warning("%s login required - relogin", acct.tag)
            if not await acct.relogin():
                return False
        except Exception as e:
            acct.failed += 1
            reason = f"{type(e).__name__}: {e}"[:120]
            if attempt == 0 and quote is not None:
                quote = None              # stale reply target is the usual cause
                log.debug("%s send failed (%s) - retrying unquoted", acct.tag, reason)
            elif attempt == 1 and uid:
                fresh = await acct.dm_thread(uid, refresh=True)
                if fresh and fresh != thread_id:
                    log.debug("%s thread moved %s -> %s", acct.tag, thread_id, fresh)
                    thread_id = fresh
                log.debug("%s send failed again (%s) - retrying on fresh thread",
                          acct.tag, reason)
            else:
                log.warning("%s send failed (%d/%d): %s",
                            acct.tag, attempt + 1, RETRIES, reason)
            await asyncio.sleep(delay * random.uniform(0.8, 1.4))
            delay = min(delay * 1.7, 8.0)
    acct.dropped += 1
    return False


async def say(acct, thread_id: int, text: str):
    """Command/status send: priority lane, never waits behind a burst."""
    if acct is None or not acct.online:
        return
    if len(ACCOUNTS) > 1:
        text = f"{acct.tag} {text}"
    try:
        await send_one(acct, int(thread_id), "", None, text, prio=True)
    except Exception as e:
        log.warning("%s status send failed: %s", acct.tag, e)


def say_async(acct, thread_id: int, text: str):
    if not ACK or getattr(acct, "rapid", False):
        return
    watch(say(acct, thread_id, text))


def ack_now(acct, thread_id: int, text: str):
    """Forced, non-blocking ack: fires before any resolution work."""
    watch(say(acct, thread_id, text))


# ----------------------------- TASKS ----------------------------------------
@dataclass(eq=False)
class SwipeTask:
    acct: object
    thread_id: int
    target_id: str
    target_name: str
    per_message: int
    loop_interval: float
    texts: list = field(default_factory=list)
    pinned: bool = False
    mode: str = "basic"          # basic | big | text
    self_driven: bool = False
    priority: bool = False
    offset: int = 0
    inflight: int = 0
    queue: object = None
    last_msg: object = None
    last_quote: object = None
    running: bool = True
    children: set = field(default_factory=set)
    tail: object = None

    def body(self, i: int) -> str:
        if self.mode == "big":
            tpl = BIG_TEXTS[(self.offset + i) % len(BIG_TEXTS)]
            return render_big(tpl, self.target_name)
        if self.texts:
            return self.texts[i % len(self.texts)]
        return random.choice(REPLY_TEXTS)

    def payloads(self) -> list[str]:
        out = []
        for i in range(self.per_message):
            text = self.body(i)
            if self.mode == "big":
                out.extend(split_big(text))
            else:
                out.append(text)
        return out

    def push(self, msg, quote=None, force: bool = False):
        if self.pinned and not force and self.last_msg is not None:
            return
        self.last_msg = msg
        if quote is not None:
            self.last_quote = quote
        if self.queue is None:
            return
        if self.queue.full():
            try:
                self.queue.get_nowait()
            except Exception:
                pass
        self.queue.put_nowait((msg, quote or self.last_quote))

    def child(self, coro):
        t = watch(coro)
        self.children.add(t)
        t.add_done_callback(self.children.discard)
        return t

    def start(self):
        self.queue = asyncio.Queue(maxsize=MAX_PENDING)
        self.child(self._worker())
        if self.loop_interval > 0 or self.self_driven:
            self.child(self._looper())

    def stop(self):
        self.running = False
        for t in list(self.children):
            t.cancel()

    async def drain(self):
        if self.children:
            await asyncio.gather(*list(self.children), return_exceptions=True)
            self.children.clear()

    async def _worker(self):
        while self.running:
            try:
                msg, quote = await asyncio.wait_for(self.queue.get(), 0.5)
            except asyncio.TimeoutError:
                continue
            except asyncio.CancelledError:
                return
            if not self.running:
                return
            # strict per-target ordering: message N+1's burst never starts
            # before N's, so a fast chat is answered in the order it arrived.
            prev, self.tail = self.tail, None
            self.tail = self.child(self._chain(prev, msg, quote))

    async def _chain(self, prev, msg, quote):
        if prev is not None:
            try:
                await prev
            except (Exception, asyncio.CancelledError):
                pass
        if self.running:
            await self._burst(msg, quote)

    async def _burst(self, msg, quote):
        gate = self.acct.prio_burst_gate if self.priority else self.acct.burst_gate
        async with gate:
            if not self.running:
                return
            self.inflight += 1
            try:
                if quote is None or not getattr(quote, "usable", False):
                    fetched = await self.acct.quote_for(self.thread_id, msg)
                    if fetched is not None and fetched.usable:
                        quote = fetched
                        self.last_quote = fetched
                built = quote.build() if quote is not None else None

                rapid = getattr(self.acct, "rapid", False)
                stagger = 0.0 if rapid else STAGGER
                t0 = time.monotonic()
                payloads = self.payloads()

                if self.acct.typing:
                    self.acct.typing_ping(self.thread_id)

                async def one(text, q=built):
                    if not self.running:
                        return
                    await send_one(self.acct, self.thread_id, self.target_id, q, text,
                                   prio=self.priority)
                    if stagger:
                        await asyncio.sleep(stagger)

                await asyncio.gather(*(one(p) for p in payloads),
                                     return_exceptions=True)

                if DEBUG:
                    ms = (time.monotonic() - t0) * 1000
                    log.info("%s burst of %d msgs done in %.0f ms (%.1f msg/s)%s",
                             self.acct.tag, len(payloads), ms,
                             len(payloads) / max(ms / 1000, 0.001),
                             " [rapid]" if rapid else "")
            finally:
                self.inflight = max(self.inflight - 1, 0)

    async def _looper(self):
        """Self-driven tasks (big mode) keep firing whether or not the target
        ever speaks, until /stop cancels them."""
        while self.running:
            gap = self.loop_interval if self.loop_interval > 0 else 0.05
            await asyncio.sleep(gap)
            if not self.running:
                return
            if self.self_driven:
                idle = self.tail is None or self.tail.done()
                if self.queue.empty() and idle:
                    self.push(_BLANK, None, force=True)
            elif self.queue.empty() and self.last_msg is not None:
                self.push(self.last_msg, self.last_quote, force=True)


# ----------------------------- NAME LOCK ------------------------------------
@dataclass(eq=False)
class NameLock:
    acct: object
    thread_id: int
    name: str
    interval: float = NAMELOCK_INTERVAL
    running: bool = True
    hits: int = 0
    task: object = None


# ----------------------------- NAME SPAM ------------------------------------
@dataclass(eq=False)
class NameSpam:
    """Continuous title rewrite. Writes at NC_RATE per second while the emoji
    steps once per NC_EMOJI_SECS; a zero-width pad flips on every write so
    consecutive titles always differ. Only /stop ends it."""
    acct: object
    thread_id: int
    name: str
    emojis: list
    rate: float = NC_RATE
    running: bool = True
    hits: int = 0
    fails: int = 0
    task: object = None
    sup: object = None
    idx: int = 0
    last_step: float = 0.0
    inflight: int = 0
    flip: int = 0

    def next_title(self) -> str:
        now = time.monotonic()
        if now - self.last_step >= NC_EMOJI_SECS:
            self.last_step = now
            self.idx = (self.idx + 1) % len(self.emojis)
        self.flip ^= 1
        pad = "\u200b" if self.flip else "\u200b\u200b"
        return f"{self.name} {self.emojis[self.idx]}{pad}"


# ----------------------------- ACCOUNT --------------------------------------
class Account:
    def __init__(self, index: int, slot_file: str, sessionid: str = "",
                 cookie_file: str = ""):
        self.index = index
        self.alias = str(index + 1)
        self.slot_file = slot_file
        self.sessionid = sessionid
        self.cookie_file = cookie_file

        self.client = Client()
        self.client.delay_range = None if IG_DELAY == 0 else [IG_DELAY, IG_DELAY]
        ensure_ids(self.client)
        tune_transport(self.client)
        self.proxy = ""

        workers = SYNC_WORKERS if len(ACCOUNTS) < 6 else max(8, SYNC_WORKERS // 2)
        self.send_pool = ThreadPoolExecutor(max_workers=workers,
                                            thread_name_prefix=f"send{index}")
        self.poll_pool = ThreadPoolExecutor(max_workers=POLL_WORKERS,
                                            thread_name_prefix=f"poll{index}")
        self.react_pool = ThreadPoolExecutor(max_workers=REACT_WORKERS,
                                             thread_name_prefix=f"react{index}")
        self.cmd_pool = ThreadPoolExecutor(max_workers=CMD_WORKERS,
                                           thread_name_prefix=f"cmd{index}")
        self.title_pool = ThreadPoolExecutor(max_workers=NC_INFLIGHT + 1,
                                             thread_name_prefix=f"title{index}")
        self.io_pool = ThreadPoolExecutor(max_workers=2,
                                          thread_name_prefix=f"io{index}")

        self.limiter = RateLimiter(MAX_RPS)
        self.prio_limiter = RateLimiter(PRIO_RPS)
        self.gate = Gate(BURST)
        self.burst_gate = asyncio.Semaphore(PARALLEL_BURSTS)
        self.prio_burst_gate = asyncio.Semaphore(max(4, PARALLEL_BURSTS // 2))
        self._thread_gates: dict[int, Gate] = {}
        self.tasks: dict[str, SwipeTask] = {}
        self.locks: dict[int, NameLock] = {}
        self.namespam: dict[int, NameSpam] = {}
        self.active_threads: set[int] = set()
        self.seen: set = set()
        self.seen_order: deque = deque()
        self._known: dict[int, set] = {}
        self._window: dict[int, int] = {}
        self._gapping: set[int] = set()
        self._texts: dict[str, tuple] = {}
        self._text_order: deque = deque()
        self.snipes: dict[int, deque] = {}
        self.username = ""
        self.viewer_id = ""
        self.online = False
        self.sent = 0
        self.failed = 0
        self.dropped = 0
        self.reacted = 0
        self.strikes = 0
        self.clean = 0
        self.paused_until = 0.0
        self.stopped = False
        self.rapid = RAPID_DEFAULT
        self.react = REACT_DEFAULT
        self.emoji = REACT_EMOJI
        self.typing = False
        self.ghost = False
        self._typing_fails = 0
        self._react_fails = 0
        self._react_inflight = 0
        self._rot = 0
        self._crot = 0
        self._sweeping = False
        self._last_save = 0.0
        self.bg: list = []
        self._uid_cache: dict[str, str] = {}
        self._thread_cache: dict[str, int] = {}
        self._save_lock = asyncio.Lock()

    @property
    def tag(self) -> str:
        return f"[@{self.username or self.alias}]"

    def apply_proxy(self, url: str) -> bool:
        """Swap the proxy on a live client. No reconnect needed, the next
        request just goes through it."""
        self.proxy = (url or "").strip()
        try:
            self.client.set_proxy(self.proxy)
        except Exception as e:
            log.warning("%s proxy rejected: %s", self.tag, e)
            self.proxy = ""
            return False
        READ.reset()
        return True

    def arm_proxy(self):
        """Attach the configured proxy before the first request, so a resumed
        session never goes out from the host IP."""
        if PROXY and self.proxy != PROXY:
            if self.apply_proxy(PROXY):
                log.info("%s proxy armed: %s", self.tag, mask_proxy(self.proxy))

    def thread_gate(self, thread_id: int) -> Gate:
        """Per-thread send cap: concurrent writes to one thread collide in
        Instagram's backend when the other side is a bot too."""
        tid = int(thread_id)
        gate = self._thread_gates.get(tid)
        if gate is None:
            gate = Gate(THREAD_SENDS)
            self._thread_gates[tid] = gate
        return gate

    def apply_rapid(self, on: bool):
        self.rapid = bool(on)
        self.gate.set_limit(RAPID_BURST if self.rapid else BURST)
        if self.username:
            RAPID_STATE[norm_name(self.username)] = self.rapid
            save_rapid()

    def apply_react(self, on=None, emoji=None):
        if on is not None:
            self.react = bool(on)
        if emoji:
            self.emoji = emoji
            self.react = True
        if self.react:
            self._react_fails = 0
        if self.username:
            REACT_STATE[norm_name(self.username)] = {"on": self.react,
                                                     "emoji": self.emoji}
            save_react()

    def apply_flags(self, typing=None, ghost=None):
        if typing is not None:
            self.typing = bool(typing)
        if ghost is not None:
            self.ghost = bool(ghost)
        if self.username:
            FLAGS[norm_name(self.username)] = {"typing": self.typing,
                                               "ghost": self.ghost}
            save_flags()

    def note_success(self):
        self.strikes = 0
        self.clean += 1
        if self.clean % 8 == 0:
            self.limiter.recover()
        if self.clean % 20 == 0:
            COOLDOWN.ok()

    def strike(self, why: str):
        self.strikes += 1
        if self.strikes >= STRIKE_PAUSE:
            self.paused_until = time.monotonic() + PAUSE_SECONDS
            self.strikes = 0
            log.warning("%s parking for %.0fs (%s)", self.tag, PAUSE_SECONDS, why)

    async def _run(self, fn, *args, **kwargs):
        if kwargs:
            fn = functools.partial(fn, **kwargs)
        return await asyncio.wrap_future(self.send_pool.submit(fn, *args))

    async def _poll(self, fn, *args, **kwargs):
        if kwargs:
            fn = functools.partial(fn, **kwargs)
        return await asyncio.wrap_future(self.poll_pool.submit(fn, *args))

    async def _cmd(self, fn, *args, **kwargs):
        if kwargs:
            fn = functools.partial(fn, **kwargs)
        return await asyncio.wrap_future(self.cmd_pool.submit(fn, *args))

    async def _title(self, fn, *args, **kwargs):
        if kwargs:
            fn = functools.partial(fn, **kwargs)
        return await asyncio.wrap_future(self.title_pool.submit(fn, *args))

    async def _io(self, fn, *args):
        return await asyncio.wrap_future(self.io_pool.submit(fn, *args))

    # ---------- session ----------
    def _read_cookie_file(self) -> str:
        raw = open(self.cookie_file, "r", encoding="utf-8", errors="replace").read()
        sid = sid_from_blob(raw)
        if not sid:
            raise RuntimeError(f"no sessionid found in {self.cookie_file}")
        return sid

    def _sid(self) -> str:
        return ((self.client.settings.get("cookies") or {}).get("sessionid") or "")

    async def dump(self, force: bool = False):
        if not self.online or not self.viewer_id:
            return
        now = time.monotonic()
        if not force and now - self._last_save < max(SESSION_SAVE * 0.5, 5.0):
            return
        self._last_save = now
        async with self._save_lock:
            try:
                settings = self.client.get_settings()
            except Exception as e:
                log.debug("%s get_settings failed: %s", self.tag, e)
                settings = dict(getattr(self.client, "settings", {}) or {})
            sid = ((settings.get("cookies") or {}).get("sessionid") or self._sid())
            if not sid:
                log.debug("%s not dumping, no sessionid", self.tag)
                return
            settings.setdefault("cookies", {})["sessionid"] = sid

            target = STORE.slot(self.viewer_id)
            try:
                if os.path.exists(target):
                    try:
                        with open(target, "r", encoding="utf-8") as fh:
                            backup = fh.read()
                        await self._io(atomic_write_text, target + ".bak", backup)
                    except Exception:
                        pass
                await self._io(atomic_write_json, target, settings)
                await self._io(atomic_write_text, STORE.sidecar(target), sid)
                self.slot_file = target
            except Exception as e:
                log.warning("%s session save failed: %s", self.tag, e)

    async def finalize(self, info, sid: str = ""):
        self.username = (getattr(info, "username", "") or "").lower()
        self.viewer_id = str(getattr(info, "pk", "") or "")
        if not self.viewer_id:
            self.viewer_id = (sid or self._sid()).split("%")[0].split(":")[0]
        self.online = True
        SELF_IDS.add(self.viewer_id)

        tune_transport(self.client)
        self.slot_file = STORE.adopt(self.slot_file, self.viewer_id)
        await self.dump(force=True)

        if self.username:
            key = norm_name(self.username)
            saved = RAPID_STATE.get(key)
            if saved is not None:
                self.rapid = saved
            conf = REACT_STATE.get(key)
            if conf:
                self.react = bool(conf.get("on", True))
                self.emoji = conf.get("emoji") or REACT_EMOJI
            flags = FLAGS.get(key)
            if flags:
                self.typing = bool(flags.get("typing"))
                self.ghost = bool(flags.get("ghost"))
            self.gate.set_limit(RAPID_BURST if self.rapid else BURST)

        log.info("%s logged in (id %s) session=%s rapid=%s react=%s%s",
                 self.tag, self.viewer_id, self.slot_file,
                 "on" if self.rapid else "off", "on" if self.react else "off",
                 f" ({self.emoji})" if self.react else "")

        # armed for resumes already; this covers the fresh-login path only
        if PROXY and self.proxy != PROXY:
            if self.apply_proxy(PROXY):
                try:
                    await self._run(self.client.account_info)
                    log.info("%s proxy live: %s", self.tag, mask_proxy(self.proxy))
                except Exception as e:
                    log.warning("%s proxy %s failed (%s) - direct instead",
                                self.tag, mask_proxy(self.proxy), e)
                    self.apply_proxy("")

    async def login(self) -> bool:
        STORE.prepare()
        # proxy first: nothing below leaves from the host IP if it is set
        self.arm_proxy()

        stored = ""
        if os.path.exists(self.slot_file):
            try:
                self.client.load_settings(self.slot_file)
                stored = self._sid()
            except Exception as e:
                log.warning("%s session unreadable: %s", self.tag, e)
            if not stored:
                try:
                    with open(STORE.sidecar(self.slot_file), "r", encoding="utf-8") as fh:
                        stored = fh.read().strip()
                except Exception:
                    pass
            # load_settings overwrites the uuids, so repair them here, after
            # the file is in memory and before any request goes out.
            ensure_ids(self.client)

        sid = self.sessionid or stored
        if not sid and self.cookie_file:
            try:
                sid = self._read_cookie_file()
            except Exception as e:
                log.error("%s %s", self.tag, e)
                return False

        info = None
        if stored:
            try:
                info = await self._run(self.client.account_info)
            except LOGIN_EXC as e:
                log.info("%s stored session stale (%s) - relogin", self.tag, e)
                info = None
            except Exception as e:
                log.warning("%s stored session check failed: %s", self.tag, e)
                info = None
                if self.proxy:
                    log.warning("%s proxy %s dead - direct retry",
                                self.tag, mask_proxy(self.proxy))
                    self.apply_proxy("")
                    try:
                        info = await self._run(self.client.account_info)
                    except Exception:
                        info = None

        if info is None:
            if not sid:
                log.error("%s no sessionid and no usable stored session", self.tag)
                return False
            try:
                await self._run(self.client.login_by_sessionid, sid)
                info = await self._run(self.client.account_info)
            except (LoginRequired, ClientLoginRequired, ChallengeRequired) as e:
                log.error("%s sessionid rejected (%s) - grab a fresh one", self.tag, e)
                return False
            except Exception as e:
                log.error("%s login failed: %s", self.tag, e)
                return False

        if info is None:
            log.error("%s login produced no account info", self.tag)
            return False

        await self.finalize(info, sid)
        return True

    async def relogin(self) -> bool:
        self.online = False
        try:
            return await self.login()
        except Exception as e:
            log.error("%s relogin failed: %s", self.tag, e)
            return False

    async def autosave_loop(self):
        while not STOP.is_set() and not self.stopped:
            await asyncio.sleep(SESSION_SAVE)
            if self.online:
                await self.dump()

    def spawn_loops(self):
        self.bg.append(watch(self.poll_loop()))
        self.bg.append(watch(self.cmd_loop()))
        self.bg.append(watch(self.autosave_loop()))

    # ---------- sends ----------
    def _send_sync(self, thread_id: int, quote, text: str):
        kwargs = {"thread_ids": [int(thread_id)]}
        if quote is not None:
            kwargs["reply_to_message"] = quote
        try:
            return self.client.direct_send(text, send_attribute=ATTR, **kwargs)
        except TypeError:
            return self.client.direct_send(text, **kwargs)

    async def send(self, thread_id: int, quote, text: str):
        return await self._run(self._send_sync, int(thread_id), quote, text)

    async def send_prio(self, thread_id: int, quote, text: str):
        return await self._cmd(self._send_sync, int(thread_id), quote, text)

    # ---------- reactions / typing / seen ----------
    def _react_sync(self, thread_id: int, message_id: str, emoji: str, ctx):
        fn = getattr(self.client, "direct_send_reaction", None)
        if fn is not None:
            try:
                return fn(int(thread_id), str(message_id), emoji, ctx)
            except TypeError:
                return fn(int(thread_id), str(message_id), emoji)
        fn = getattr(self.client, "direct_react", None)
        if fn is not None:
            return fn(int(thread_id), str(message_id), emoji)
        raise RuntimeError("no reaction method in this instagrapi build")

    async def react_msg(self, thread_id: int, sent) -> bool:
        if not self.react or not sent:
            return False
        mid = str(getattr(sent, "id", "") or "")
        if not mid:
            return False
        if self._react_inflight >= REACT_MAX_INFLIGHT:
            return False
        ctx = getattr(sent, "client_context", None)
        self._react_inflight += 1
        try:
            await asyncio.wrap_future(
                self.react_pool.submit(self._react_sync, thread_id, mid, self.emoji, ctx))
            self.reacted += 1
            self._react_fails = 0
            if DEBUG:
                log.info("%s reacted %s on thread=%s msg=%s",
                         self.tag, self.emoji, thread_id, mid)
            return True
        except Exception as e:
            self._react_fails += 1
            log.debug("%s react failed (%s): %s", self.tag, mid, e)
            if self._react_fails >= 3:
                log.warning("%s reactions keep failing - disabling for this account",
                            self.tag)
                self.apply_react(on=False)
            return False
        finally:
            self._react_inflight = max(self._react_inflight - 1, 0)

    def react_later(self, thread_id: int, sent):
        if not self.react or not sent:
            return
        watch(self.react_msg(thread_id, sent))

    def _typing_sync(self, thread_id: int, on: bool):
        for name in ("direct_thread_typing", "direct_send_typing"):
            fn = getattr(self.client, name, None)
            if fn is None:
                continue
            try:
                return fn(int(thread_id), bool(on))
            except TypeError:
                try:
                    return fn(int(thread_id), is_typing=bool(on))
                except TypeError:
                    return fn(int(thread_id))
        raise RuntimeError("no typing method in this instagrapi build")

    async def typing_on(self, thread_id: int):
        if not self.typing:
            return
        try:
            await self._run(self._typing_sync, thread_id, True)
        except Exception as e:
            self._typing_fails += 1
            log.debug("%s typing failed: %s", self.tag, e)
            if self._typing_fails >= 3:
                log.warning("%s typing unsupported here - off", self.tag)
                self.apply_flags(typing=False)

    def typing_ping(self, thread_id: int):
        if self.typing:
            watch(self.typing_on(thread_id))

    def _seen_sync(self, thread_id: int, item_id: str = ""):
        for name in ("direct_thread_mark_seen", "direct_send_seen"):
            fn = getattr(self.client, name, None)
            if fn is None:
                continue
            try:
                return fn(int(thread_id), item_id or None)
            except TypeError:
                return fn(int(thread_id))
        raise RuntimeError("no seen method in this instagrapi build")

    async def mark_seen(self, thread_id: int, item_id: str = ""):
        try:
            await self._run(self._seen_sync, thread_id, item_id)
        except Exception as e:
            log.debug("%s mark_seen failed: %s", self.tag, e)

    async def quote_for(self, thread_id: int, msg) -> Quote | None:
        quote = Quote.of(msg)
        if quote.usable:
            return quote
        if not quote.id:
            return None
        try:
            fetched = await self._run(self.client.direct_message, int(thread_id), quote.id)
            if fetched is not None and getattr(fetched, "client_context", None):
                return Quote.of(fetched)
        except DirectMessageNotFound:
            pass
        except Exception as e:
            log.debug("%s quote refetch failed: %s", self.tag, e)
        return quote

    # ---------- titles ----------
    def _title_sync(self, thread_id: int) -> str:
        th = self.client.direct_thread(int(thread_id))
        return title_of_thread(th)

    async def title_of(self, thread_id: int) -> str:
        return await self._run(self._title_sync, thread_id)

    def _edit_title_sync(self, thread_id: int, title: str, previous: str):
        for name in ("direct_thread_edit_title", "direct_thread_update_title",
                     "direct_thread_rename"):
            fn = getattr(self.client, name, None)
            if fn is None:
                continue
            try:
                return fn(int(thread_id), title, previous or None)
            except TypeError:
                return fn(int(thread_id), title)
        raise RuntimeError("no title edit method in this instagrapi build")

    async def set_title(self, thread_id: int, title: str, previous: str = ""):
        return await self._title(self._edit_title_sync, thread_id, title, previous)

    async def _lock_loop(self, lock: NameLock):
        while lock.running:
            await asyncio.sleep(lock.interval)
            if not lock.running or self.stopped:
                return
            try:
                current = await self.title_of(lock.thread_id)
            except ThreadNotFound:
                lock.running = False
                return
            except Exception as e:
                log.debug("%s lock read failed %s: %s", self.tag, lock.thread_id, e)
                continue
            if current.strip() == lock.name.strip():
                continue
            try:
                await self.set_title(lock.thread_id, lock.name, current)
                lock.hits += 1
                log.info("%s namelock restored %r (was %r) x%d",
                         self.tag, lock.name, current, lock.hits)
            except Exception as e:
                log.debug("%s lock write failed %s: %s", self.tag, lock.thread_id, e)

    def lock_thread(self, thread_id: int, name: str, interval: float = 0.0) -> NameLock:
        tid = int(thread_id)
        old = self.locks.pop(tid, None)
        if old:
            old.running = False
            if old.task:
                old.task.cancel()
        lock = NameLock(acct=self, thread_id=tid, name=name,
                        interval=max(interval or NAMELOCK_INTERVAL, 0.5))
        self.locks[tid] = lock
        lock.task = watch(self._lock_loop(lock))
        return lock

    def unlock_thread(self, thread_id) -> bool:
        lock = self.locks.pop(int(thread_id), None)
        if lock is None:
            return False
        lock.running = False
        if lock.task:
            lock.task.cancel()
        return True

    # ---------- name spam (unstoppable) ----------
    def _nc_push(self, nc: NameSpam, title: str):
        nc.inflight += 1

        async def run():
            try:
                await self.set_title(nc.thread_id, title, "")
                nc.hits += 1
                nc.fails = 0
                if DEBUG:
                    log.info("%s nc -> %r x%d", self.tag, title, nc.hits)
            except Exception as e:
                nc.fails += 1
                log.debug("%s nc write failed: %s", self.tag, e)
            finally:
                nc.inflight = max(nc.inflight - 1, 0)

        watch(run())

    async def _nc_loop(self, nc: NameSpam):
        """Never returns on its own: only nc.running False or a stopped account
        ends it. Failures are retried on the next tick forever."""
        period = 1.0 / max(nc.rate, 1.0)
        nc.last_step = time.monotonic()
        while nc.running and not self.stopped:
            t0 = time.monotonic()
            try:
                if nc.inflight < NC_INFLIGHT:
                    self._nc_push(nc, nc.next_title())
            except Exception as e:
                log.debug("%s nc tick failed: %s", self.tag, e)
            await asyncio.sleep(max(period - (time.monotonic() - t0), 0.01))

    async def _nc_supervise(self, nc: NameSpam):
        """Watchdog: if the writer ever dies while nc is meant to run, restart
        it. Nothing but /stop is allowed to end this."""
        while nc.running and not self.stopped:
            await asyncio.sleep(3)
            if not nc.running or self.stopped:
                return
            if nc.task is None or nc.task.done():
                log.info("%s nc writer restarting thread=%s", self.tag, nc.thread_id)
                nc.task = watch(self._nc_loop(nc))

    def start_nc(self, thread_id: int, name: str, emojis: list) -> NameSpam:
        tid = int(thread_id)
        nc = self.namespam.get(tid)
        if nc is not None and nc.running:
            # reconfigure in place, no gap, no restart
            nc.name = name
            nc.emojis = emojis
            nc.idx = 0
            nc.fails = 0
            nc.last_step = time.monotonic()
            if nc.task is None or nc.task.done():
                nc.task = watch(self._nc_loop(nc))
            if nc.sup is None or nc.sup.done():
                nc.sup = watch(self._nc_supervise(nc))
            return nc

        self.stop_nc(tid)
        self.unlock_thread(tid)
        nc = NameSpam(acct=self, thread_id=tid, name=name, emojis=emojis)
        self.namespam[tid] = nc
        nc.task = watch(self._nc_loop(nc))
        nc.sup = watch(self._nc_supervise(nc))
        return nc

    def stop_nc(self, thread_id) -> bool:
        nc = self.namespam.pop(int(thread_id), None)
        if nc is None:
            return False
        nc.running = False
        for t in (nc.task, nc.sup):
            if t:
                t.cancel()
        return True

    def stop_all_nc(self) -> int:
        n = len(self.namespam)
        for tid in list(self.namespam):
            self.stop_nc(tid)
        return n

    # ---------- targets ----------
    async def uid_of(self, name: str) -> str:
        name = clean_token(name)
        if not name:
            return ""
        if name.isdigit():
            return name
        if name in self._uid_cache:
            return self._uid_cache[name]
        uid = ""
        try:
            uid = str(await self._run(self.client.user_id_from_username, name))
        except Exception:
            try:
                info = await self._run(self.client.user_info_by_username, name)
                uid = str(getattr(info, "pk", "") or "")
            except Exception as e:
                log.warning("%s cannot resolve @%s: %s", self.tag, name, e)
                return ""
        if uid:
            self._uid_cache[name] = uid
        return uid

    def _probe_send(self, uid: int, text: str):
        try:
            return self.client.direct_send(text, user_ids=[int(uid)])
        except TypeError:
            return self.client.direct_send(text, users=[int(uid)])

    async def dm_thread(self, uid: str, refresh: bool = False) -> int | None:
        cached = self._thread_cache.get(uid)
        if cached and not refresh:
            return cached
        try:
            payload = await self._run(self.client.direct_thread_by_participants, [int(uid)])
            tid = thread_id_of(payload)
            if tid:
                self._thread_cache[uid] = tid
                return tid
        except Exception as e:
            log.debug("%s by_participants failed for %s: %s", self.tag, uid, e)

        for probe in ("\u200b", "."):
            try:
                resp = await self._run(self._probe_send, uid, probe)
                tid = thread_id_of(resp) or thread_id_of(
                    getattr(self.client, "last_json", None))
                if tid:
                    self._thread_cache[uid] = tid
                    return tid
            except Exception as e:
                log.debug("%s probe send failed for %s: %s", self.tag, uid, e)
        return None

    async def resolve_pairs(self, th, tid: int, names: dict, tokens: list):
        group = is_group(th)
        by_name = {n: u for u, n in names.items() if n}

        if not tokens:
            if group:
                tokens = list(names.keys())
            else:
                tokens = [u for u in names if u != self.viewer_id]

        wanted: list[tuple[str, str]] = []
        for tok in tokens:
            tok = clean_token(tok)
            if not tok:
                continue
            uid = None
            if tok.isdigit():
                uid = tok
            elif tok in by_name:
                uid = by_name[tok]
            elif tok in names:
                uid = tok
            else:
                uid = await self.uid_of(tok)
            if not uid or is_self(uid):
                continue
            wanted.append((uid, names.get(uid) or tok))

        async def place(uid, label):
            if uid in names:
                return (tid, uid, label)
            target_tid = await self.dm_thread(uid)
            if target_tid is None:
                log.warning("%s no thread for @%s", self.tag, label)
                return None
            return (target_tid, uid, label)

        got = await asyncio.gather(*(place(u, l) for u, l in wanted),
                                   return_exceptions=True)
        out, seen = [], set()
        for item in got:
            if not isinstance(item, tuple) or item[1] in seen:
                continue
            seen.add(item[1])
            out.append(item)
        return out

    # ---------- tasks ----------
    async def spawn(self, ack_thread: int, pairs, replies, interval, texts,
                    mode: str = "basic", self_driven: bool = False,
                    priority: bool = True, quiet: bool = False):
        started, made = [], []
        for tid, uid, uname in pairs:
            k = task_key(tid, uid)
            old = self.tasks.pop(k, None)
            if old:
                old.stop()
            task = SwipeTask(
                acct=self, thread_id=tid, target_id=uid, target_name=uname,
                per_message=replies, loop_interval=interval or 0.0,
                texts=list(texts), mode=mode, self_driven=self_driven,
                priority=priority, offset=random.randrange(len(BIG_TEXTS)),
            )
            self.tasks[k] = task
            self.active_threads.add(tid)
            task.start()
            made.append(task)
            started.append(uname or uid)
        log.info("%s spawn[%s%s] thread=%s targets=%s replies=%s gap=%s rapid=%s react=%s",
                 self.tag, mode, "+endless" if self_driven else "", ack_thread,
                 started, replies, interval, self.rapid,
                 f"{self.emoji}" if self.react else "off")
        if not quiet:
            ack = f"{'bigspam' if mode == 'big' else ('sending' if texts else 'swiping')} " \
                  + " ".join("@" + s for s in started) + f" x{replies}"
            if self_driven:
                ack += " endless"
            if texts:
                ack += f"\n{texts[0][:80]}"
            if interval:
                ack += f"\ngap {interval}s"
            ack_now(self, ack_thread, ack)
        return made

    def _forget_thread(self, tid: int):
        self._window.pop(tid, None)
        self._known.pop(tid, None)
        self._gapping.discard(tid)
        if tid not in self.active_threads and tid not in self.namespam:
            self._thread_gates.pop(tid, None)

    def stop_tasks(self, thread_id=None) -> int:
        if thread_id is None:
            victims = list(self.tasks.values())
            self.tasks.clear()
            for tid in list(self.active_threads):
                self._forget_thread(tid)
            self.active_threads.clear()
            for lock in list(self.locks.values()):
                lock.running = False
                if lock.task:
                    lock.task.cancel()
            self.locks.clear()
            for tid in list(self._thread_gates):
                if tid not in self.active_threads and tid not in self.namespam:
                    self._thread_gates.pop(tid, None)
        else:
            victims = [v for v in self.tasks.values() if v.thread_id == thread_id]
            for k in [k for k, v in self.tasks.items() if v.thread_id == thread_id]:
                del self.tasks[k]
            self.active_threads = {v.thread_id for v in self.tasks.values()}
            self._forget_thread(int(thread_id))
        for v in victims:
            v.stop()
        return len(victims)

    # ---------- polling ----------
    def remember(self, msg_id: str) -> bool:
        if msg_id in self.seen:
            return False
        self.seen.add(msg_id)
        self.seen_order.append(msg_id)
        while len(self.seen_order) > SEEN_MAX:
            self.seen.discard(self.seen_order.popleft())
        return True

    def cache_text(self, msg_id: str, name: str, text: str):
        if not msg_id:
            return
        self._texts[msg_id] = (name, text)
        self._text_order.append(msg_id)
        while len(self._text_order) > TEXT_CACHE:
            self._texts.pop(self._text_order.popleft(), None)

    def note_vanished(self, tid: int, gone_ids):
        buf = self.snipes.get(tid)
        if buf is None:
            buf = deque(maxlen=SNIPE_MAX)
            self.snipes[tid] = buf
        for mid in gone_ids:
            rec = self._texts.get(mid)
            if rec and rec[1]:
                buf.append(rec)

    def window_for(self, tid: int) -> int:
        return self._window.get(tid, WATCH_MSGS)

    async def _thread_history(self, tid: int, amount: int):
        try:
            return await self._poll(self.client.direct_thread, int(tid), amount)
        except TypeError:
            return await self._poll(self.client.direct_thread, int(tid))

    async def _cmd_history(self, tid: int):
        try:
            return await self._cmd(self.client.direct_thread, int(tid), CMD_MSGS)
        except TypeError:
            return await self._cmd(self.client.direct_thread, int(tid))

    async def _sweep(self):
        try:
            return await self._poll(self.client.direct_threads, POLL_THREADS,
                                    thread_message_limit=POLL_MSGS, full=False)
        except TypeError:
            pass
        try:
            return await self._poll(self.client.direct_threads, POLL_THREADS,
                                    thread_message_limit=POLL_MSGS)
        except TypeError:
            return await self._poll(self.client.direct_threads, POLL_THREADS)

    async def _gap_fill(self, tid: int):
        """A whole window came back unseen: read deeper right now instead of
        waiting for the next tick."""
        if tid in self._gapping:
            return
        self._gapping.add(tid)
        try:
            th = await self._thread_history(tid, self.window_for(tid))
            if th is not None:
                await self.scan(th, full=True)
        except Exception as e:
            log.debug("%s gap fill %s failed: %s", self.tag, tid, e)
        finally:
            self._gapping.discard(tid)

    async def seed_from_history(self, tasks, tid: int):
        live = [t for t in tasks if t.running and t.thread_id == tid]
        if not live:
            return
        try:
            th = await self._thread_history(tid, SEED_MSGS)
        except Exception as e:
            log.warning("%s seed fetch failed: %s", self.tag, e)
            th = None

        by_target = {t.target_id: t for t in live}
        filled = 0
        for msg in ((th.messages if th is not None else None) or []):
            sender = str(msg.user_id or "")
            task = by_target.get(sender)
            if task is None or task.last_msg is not None:
                continue
            mid = str(getattr(msg, "id", "") or "")
            if mid:
                self.remember(mid)
            quote = Quote.of(msg) if getattr(msg, "client_context", None) else None
            task.push(msg, quote)
            filled += 1
            if filled >= len(live):
                break

        blank = 0
        for task in live:
            if task.last_msg is None and task.running:
                task.push(_BLANK, None)
                blank += 1

        log.info("%s seeded %d quoted, %d unquoted, thread=%s",
                 self.tag, filled, blank, tid)

    async def cmd_loop(self):
        """Fast lane: reads the newest few messages of every active thread on
        its own pool and dispatches commands the moment they land."""
        await asyncio.sleep(0.25)
        while not STOP.is_set() and not self.stopped:
            t0 = time.monotonic()
            try:
                threads = list(self.active_threads)
                if threads:
                    if len(threads) > CMD_THREADS:
                        self._crot = (self._crot + CMD_THREADS) % len(threads)
                        batch = threads[self._crot:] + threads[:self._crot]
                        batch = batch[:CMD_THREADS]
                    else:
                        batch = threads
                    res = await asyncio.gather(
                        *(self._cmd_history(tid) for tid in batch),
                        return_exceptions=True)
                    for tid, th in zip(batch, res):
                        if isinstance(th, BaseException) or th is None:
                            continue
                        await self.cmd_scan(th)
            except asyncio.CancelledError:
                return
            except RATE_EXC as e:
                self.prio_limiter.slow()
                log.debug("%s cmd lane limited: %s", self.tag, e)
                await asyncio.sleep(0.5)
                continue
            except Exception as e:
                log.debug("%s cmd poll failed: %s", self.tag, e)
                await asyncio.sleep(0.2)
                continue
            await asyncio.sleep(max(CMD_POLL - (time.monotonic() - t0), 0.005))

    async def cmd_scan(self, th):
        try:
            tid = int(th.id)
        except Exception:
            return
        names = participants(th)
        for msg in reversed(list(th.messages or [])[:CMD_MSGS]):
            mid = str(getattr(msg, "id", "") or "")
            if not mid or mid in self.seen:
                continue
            text = msg_text(msg)
            if not text.startswith("/"):
                continue
            sender = str(msg.user_id or "")
            mine = bool(msg.is_sent_by_viewer) or is_self(sender)
            if not (mine or names.get(sender, "").lower() in OWNERS):
                continue
            if not self.remember(mid):
                continue
            try:
                await handle_command(self, tid, th, names, text, sender, msg, mine)
            except Exception as e:
                log.debug("%s cmd dispatch failed: %s", self.tag, e)

    async def poll_loop(self):
        # stagger accounts so both never hit the inbox in the same instant
        await asyncio.sleep(2.0 + self.index * 3.0)
        try:
            for th in (await self._sweep()) or []:
                self.prime_thread(th)
            READ.note(True)
            log.info("%s inbox primed (proxy %s)", self.tag, mask_proxy(self.proxy))
        except Exception as e:
            READ.note(False, f"{type(e).__name__}: {e}")
            log.warning("%s prime failed: %s", self.tag, e)
            if is_block_err(e):
                log.warning("%s DM reads look soft-blocked - proxy %s",
                            self.tag, mask_proxy(self.proxy))

        last_sweep = time.monotonic()
        while not STOP.is_set() and not self.stopped:
            started = time.monotonic()
            try:
                watched = list(set(self.active_threads) | set(self.locks)
                               | set(self.namespam))
                if watched:
                    if len(watched) > WATCH_BATCH:
                        self._rot = (self._rot + WATCH_BATCH) % len(watched)
                        batch = watched[self._rot:] + watched[:self._rot]
                        batch = batch[:WATCH_BATCH]
                    else:
                        batch = watched
                    # all watched threads read concurrently on the poll pool:
                    # the hot path is no longer a serial chain of round-trips.
                    results = await asyncio.gather(
                        *(self._thread_history(tid, self.window_for(tid)) for tid in batch),
                        return_exceptions=True)
                    if results and all(isinstance(r, BaseException) for r in results):
                        READ.note(False, str(results[0]))
                    elif results:
                        READ.note(True)
                    for tid, th in zip(batch, results):
                        if isinstance(th, BaseException):
                            log.debug("%s watch poll %s: %s", self.tag, tid, th)
                            if isinstance(th, ThreadNotFound):
                                # nc keeps running even if the read 404s
                                self.active_threads.discard(tid)
                                self.unlock_thread(tid)
                                self._forget_thread(tid)
                            continue
                        if th is not None:
                            await self.scan(th, full=True)
                    if time.monotonic() - last_sweep >= FULL_SWEEP:
                        watch(self.sweep_pass())
                        last_sweep = time.monotonic()
                else:
                    await self.sweep_pass()
                    last_sweep = time.monotonic()
            except RATE_EXC as e:
                hint = retry_hint(str(e)) or 15.0
                self.limiter.slow()
                self.strike(f"poll limited: {e}")
                COOLDOWN.bump(hint)
                log.warning("%s poll rate limited - %.0fs (rps %.1f)",
                            self.tag, hint, self.limiter.rps)
                await asyncio.sleep(hint)
                continue
            except LOGIN_EXC:
                if not await self.relogin():
                    await asyncio.sleep(15)
                continue
            except asyncio.CancelledError:
                return
            except Exception as e:
                log.warning("%s poll failed: %s", self.tag, e)
                await asyncio.sleep(POLL_INTERVAL * 2)
                continue

            elapsed = time.monotonic() - started
            pace = HOT_POLL if watched else POLL_INTERVAL
            await asyncio.sleep(max(pace - elapsed, 0.01, READ.penalty))

    async def sweep_pass(self):
        if self._sweeping:
            return None
        self._sweeping = True
        try:
            threads = await self._sweep()
            await asyncio.gather(*(self.scan(th, full=False) for th in (threads or [])),
                                 return_exceptions=True)
            READ.note(True)
            return True
        except Exception as e:
            READ.note(False, f"{type(e).__name__}: {e}")
            return False
        finally:
            self._sweeping = False

    def prime_thread(self, th):
        for msg in (th.messages or []):
            mid = str(getattr(msg, "id", "") or "")
            if mid:
                self.remember(mid)

    async def scan(self, th, full: bool = False):
        try:
            tid = int(th.id)
        except Exception:
            return
        watched = full or tid in self.active_threads
        raw = list(th.messages or [])
        if not watched:
            raw = raw[:1]

        names = participants(th)

        if full and tid in self.active_threads:
            ids = {str(m.id) for m in raw if getattr(m, "id", None)}
            prev = self._known.get(tid)
            if prev is not None and ids:
                try:
                    floor = min(int(x) for x in ids)
                except Exception:
                    floor = 0
                gone = []
                for old in prev - ids:
                    try:
                        if int(old) < floor:
                            continue      # just slid out of the window
                    except Exception:
                        pass
                    gone.append(old)
                if gone:
                    self.note_vanished(tid, gone)
            self._known[tid] = ids

        # everything in this read that we have not handled yet, oldest first
        fresh: list = []
        for msg in reversed(raw):
            mid = str(getattr(msg, "id", "") or "")
            if not mid or mid in self.seen:
                continue
            fresh.append(msg)

        if watched and raw:
            want = self.window_for(tid)
            if len(fresh) >= len(raw) and len(raw) >= want and want < WATCH_MAX:
                # the whole window was new: we may be behind, read deeper now
                self._window[tid] = min(want * 2, WATCH_MAX)
                watch(self._gap_fill(tid))
            elif want > WATCH_MSGS and len(raw) < max(WATCH_MSGS // 2, 1):
                self._window[tid] = max(WATCH_MSGS, want // 2)

        pending = []
        new_count = 0

        for msg in fresh:
            mid = str(getattr(msg, "id", "") or "")
            if not self.remember(mid):
                continue
            try:
                if item_type(msg) in IGNORE_TYPES:
                    continue

                sender = str(msg.user_id or "")
                mine = bool(msg.is_sent_by_viewer) or is_self(sender)
                text = msg_text(msg)
                if text:
                    self.cache_text(mid, names.get(sender, sender), text)

                if text.startswith("/"):
                    allowed = mine or names.get(sender, "").lower() in OWNERS
                    if allowed and await handle_command(self, tid, th, names, text,
                                                        sender, msg, mine):
                        continue
                    if mine:
                        continue

                if mine:
                    continue

                new_count += 1
                quote = Quote.of(msg) if getattr(msg, "client_context", None) else None
                for t in list(self.tasks.values()):
                    if (t.running and not t.self_driven
                            and t.thread_id == tid and t.target_id == sender):
                        pending.append([t, msg, quote])
            except Exception as e:
                log.debug("%s scan item failed: %s", self.tag, e)

        if new_count and self.ghost:
            watch(self.mark_seen(tid))

        if not pending:
            return
        missing = [p for p in pending if p[2] is None]
        if missing:
            quotes = await asyncio.gather(
                *(self.quote_for(tid, m) for _, m, _ in missing),
                return_exceptions=True)
            for entry, q in zip(missing, quotes):
                if isinstance(q, Quote) and q.usable:
                    entry[2] = q
        for t, m, q in pending:
            t.push(m, q)

    async def shutdown(self):
        self.stopped = True
        for lock in list(self.locks.values()):
            lock.running = False
            if lock.task:
                lock.task.cancel()
        self.locks.clear()
        self.stop_all_nc()
        for t in self.bg:
            t.cancel()
        self.bg.clear()
        tasks = list(self.tasks.values())
        self.tasks.clear()
        self.active_threads.clear()
        for t in tasks:
            t.stop()
        await self.dump(force=True)
        await asyncio.gather(*(t.drain() for t in tasks), return_exceptions=True)
        self.online = False
        for pool in (self.send_pool, self.poll_pool, self.react_pool,
                     self.cmd_pool, self.title_pool, self.io_pool):
            try:
                pool.shutdown(wait=False)
            except Exception:
                pass


ACCOUNTS: list[Account] = []
BY_NAME: dict[str, Account] = {}
BY_ALIAS: dict[str, Account] = {}


def task_key(thread_id, uid) -> str:
    return f"{thread_id}|{uid}"


def find_account(key: str):
    key = clean_token(key)
    if key in BY_ALIAS:
        return BY_ALIAS[key]
    return BY_NAME.get(key)


def next_index() -> int:
    used = {a.index for a in ACCOUNTS}
    i = 0
    while i in used:
        i += 1
    return i


def online_count() -> int:
    return sum(1 for a in ACCOUNTS if a.online)


# ----------------------------- PASSWORD LOGIN -------------------------------
def _pw_login_sync(acct, username: str, password: str, pend: PendingAuth) -> str:
    """Runs in a worker thread. Returns "ok", "timeout", "loop" or "err:...".
    Blocks on chat codes when Instagram asks for 2FA or a challenge."""
    client = acct.client
    code = ""
    rounds = 0
    while rounds < 4:
        rounds += 1
        try:
            client.login(username, password, code)
            return "ok"
        except TwoFactorRequired as e:
            pend.kind = "2fa"
            pend.tfid = str(getattr(e, "two_factor_identifier", "") or "")
            pend.code = ""
            code = pend.ask(
                AUTH_TIMEOUT,
                f"@{username} needs a 2FA code - /code <code> within "
                f"{int(AUTH_TIMEOUT)}s")
            if not code:
                return "timeout"
            fn = getattr(client, "two_factor_login", None)
            try:
                if fn is not None:
                    try:
                        fn(code, pend.tfid)
                    except TypeError:
                        fn(code)
                    return "ok"
                client.login(username, password, code)
                return "ok"
            except TwoFactorRequired:
                code = ""
                continue
            except Exception as e:
                return f"err:{e}"
        except ChallengeRequired:
            resolve = getattr(client, "challenge_resolve", None)
            if resolve is None:
                return "err:challenge required but this build cannot resolve it"
            try:
                resolve(getattr(client, "last_json", None))
                code = ""
                continue
            except Exception as e:
                return f"err:challenge failed: {e}"
        except ChallengeSelfieNeeded:
            return "err:selfie challenge - finish it in the app, then /login <sid>"
        except Exception as e:
            return f"err:{e}"
    return "loop"


def _pw_reason(result: str) -> str:
    if result == "timeout":
        return "no code supplied in time"
    if result == "loop":
        return "too many verification rounds"
    if result.startswith("err:"):
        return result[4:]
    return result


async def password_login(control, tid: int, username: str, password: str,
                         msg_id: str = ""):
    username = clean_token(username)
    password = (password or "").strip()
    if not username or not password:
        await say(control, tid, "usage: /pw <username> <password>")
        return
    if online_count() >= MAX_ACCOUNTS:
        await say(control, tid, f"account cap reached ({MAX_ACCOUNTS})")
        return

    dup = find_account(username)
    if dup is not None and dup.online:
        await say(control, tid, f"@{username} already online as #{dup.alias}")
        return

    pend = PendingAuth(username=username, password=password, acct=control,
                       thread_id=tid, msg_id=msg_id)
    PENDING[username] = pend

    idx = next_index()
    new = Account(idx, STORE.legacy_slot(idx))
    new.username = username
    new.client.challenge_code_handler = challenge_handler(pend)
    ACCOUNTS.append(new)
    BY_ALIAS[new.alias] = new

    await say(control, tid, f"logging in @{username} ...")
    result = "err:unknown"
    try:
        result = await new._run(_pw_login_sync, new, username, password, pend)
        if result != "ok":
            await say(control, tid, f"@{username} login failed: {_pw_reason(result)}")
            return

        info = await new._run(new.client.account_info)
        await new.finalize(info)
        sid = new._sid()
        BY_NAME[new.username] = new
        new.spawn_loops()
        log.info("%s password login ok for @%s", control.tag, new.username)
        await say(control, tid,
                  f"logged in @{new.username} as #{new.alias} "
                  f"({online_count()} online)\n"
                  f"sessionid: {sid}\n"
                  f"reuse: /login {sid}")
        result = "ok"
    except Exception as e:
        log.exception("%s password login crashed: %s", control.tag, e)
        await say(control, tid, f"@{username} login crashed: {e}")
        result = "err:crash"
    finally:
        pend.cancel()
        PENDING.pop(username, None)
        if result != "ok":
            await new.shutdown()
            if new in ACCOUNTS:
                ACCOUNTS.remove(new)
            BY_ALIAS.pop(new.alias, None)
            BY_NAME.pop(new.username, None)
            SELF_IDS.discard(new.viewer_id)
        elif UNSEND_LOGIN and msg_id:
            try:
                await control._run(control.client.direct_message_unsend, str(msg_id))
            except Exception:
                pass


# ----------------------------- COMMANDS -------------------------------------
HELP = (
    f"*{BOT_NAME}* v{BOT_VER}\n"
    "_ig swipe userbot - spam, swipe, locks, lurk_\n"
    "_spam_\n"
    "/swipe  (here: this group, or the DM partner)\n"
    "/swipe @user [replies] [loop_seconds]\n"
    "/swipe user1,user2\n"
    "/big @user [n] [gap]  endless big spam till /stop\n"
    "/swipt <text> to @user [replies] [loop]\n"
    "/reply <text> [replies] [loop]  (send it as a reply to the target message)\n"
    "/spam <text> [n]  one-shot burst\n"
    "_mode_\n"
    "/rapid [on|off]  /react [on|off|emoji]  /speed <rps|max>  /sleep <s>  /wake\n"
    "_group_\n"
    "/nc <name> <emoji>  (title + emoji spam, 4x a second, only /stop ends it)\n"
    "/namelock [name] [secs]  /unlock  /rename <name>\n"
    "/kick @u  /add @u  /tagall [text]  /leave  /nuke\n"
    "_lurk_\n"
    "/snipe [n]  /seen  /ghost on|off  /typing on|off\n"
    "/inbox [n]  /dump  /whois @u  /ping  /diag  /stats  /uptime\n"
    "_net_\n"
    "/proxy  |  /proxy <url>  |  /proxy off\n"
    "_control_\n"
    "/stop  |  /stop all  |  /status  |  /accounts\n"
    "/as <username|#> /command\n"
    "/login <sessionid>  /pw <user> <pass>  /code <code>  /cancel\n"
    "/logout [#|user]  /logout hard [#|user]  /save  /relogin\n"
    "/owner list | /owner add <user> | /owner del <user>"
)


def parse_args(rest: str, default_replies: int = DEFAULT_REPLIES):
    names, replies, interval = [], default_replies, None
    for raw in re.split(r"[,\s]+", rest):
        tok = clean_token(raw)
        if not tok:
            continue
        if tok in ("loop", "continuous"):
            interval = DEFAULT_INTERVAL
        elif re.fullmatch(r"\d{1,4}(\.\d+)?", tok) and "." in tok:
            interval = float(tok)
        elif re.fullmatch(r"\d{1,2}", tok):
            replies = min(max(int(tok), 1), 25)
        elif re.fullmatch(r"[a-z0-9._]{1,30}", tok):
            names.append(tok)
    return names, replies, interval


def parse_reply_args(rest: str, default_replies: int = DEFAULT_REPLIES):
    text, bar, nums = rest.partition("|")
    if bar:
        text = text.strip()
        tail = nums.split()
    else:
        tokens = rest.split()
        tail = []
        while tokens and len(tail) < 2:
            t = tokens[-1]
            if not re.fullmatch(r"\d{1,4}(\.\d+)?", t):
                break
            tail.insert(0, tokens.pop())
        text = " ".join(tokens).strip()

    replies, interval = default_replies, None
    for tok in tail:
        if "." in tok and re.fullmatch(r"\d{1,4}(\.\d+)?", tok):
            interval = float(tok)
        elif re.fullmatch(r"\d{1,2}", tok):
            replies = min(max(int(tok), 1), 25)
    return text, replies, interval


def rest_of(text: str) -> str:
    parts = text.split(None, 1)
    return parts[1].strip() if len(parts) > 1 else ""


async def cmd_swipe(acct, tid, th, names, text, sender, msg):
    dflt = RAPID_REPLIES if acct.rapid else DEFAULT_REPLIES
    targets, replies, interval = parse_args(rest_of(text), dflt)
    # ack first, resolve after: the reply lands before any network work
    label = " ".join("@" + t for t in targets) or "thread"
    ack_now(acct, tid, f"swiping {label} x{replies}"
            + (f" loop {interval}s" if interval else ""))
    pairs = await acct.resolve_pairs(th, tid, names, targets)
    if not pairs:
        await say(acct, tid, "no valid target")
        return
    tasks = await acct.spawn(tid, pairs, replies, interval, [], quiet=True)
    watch(acct.seed_from_history(tasks, tid))


async def cmd_big(acct, tid, th, names, text, sender, msg):
    """Endless big-text spam: no waiting for the target, /stop to end."""
    targets, replies, interval = parse_args(rest_of(text), BIG_REPLIES)
    if interval is None:
        interval = BIG_INTERVAL
    label = " ".join("@" + t for t in targets) or "thread"
    ack_now(acct, tid, f"bigspam {label} x{replies} endless")
    pairs = await acct.resolve_pairs(th, tid, names, targets)
    if not pairs:
        await say(acct, tid, "no valid target")
        return
    tasks = await acct.spawn(tid, pairs, replies, interval, [],
                             mode="big", self_driven=True, quiet=True)
    for t in tasks:
        t.push(_BLANK, None)


async def cmd_swipt(acct, tid, th, names, text, sender, msg):
    rest = rest_of(text)
    seps = list(re.finditer(r"\s+to\s+", rest, re.I))
    if seps:
        body = rest[:seps[-1].start()].strip()
        tail = rest[seps[-1].end():]
    else:
        body = re.sub(r"(?:^|\s)@[a-z0-9._]{1,30}(?=\s|$)", "", rest, flags=re.I).strip()
        tail = ""
    dflt = RAPID_REPLIES if acct.rapid else DEFAULT_REPLIES
    targets, replies, interval = parse_args(tail, dflt)
    if not body:
        await say(acct, tid, "usage: /swipt <text> to @user [replies] [loop]")
        return
    label = " ".join("@" + t for t in targets) or "thread"
    ack_now(acct, tid, f"sending {label} x{replies}")
    pairs = await acct.resolve_pairs(th, tid, names, targets)
    if not pairs:
        await say(acct, tid, "no valid target")
        return
    tasks = await acct.spawn(tid, pairs, replies, interval, [body], quiet=True)
    watch(acct.seed_from_history(tasks, tid))


async def cmd_reply(acct, tid, th, names, text, sender, msg):
    dflt = RAPID_REPLIES if acct.rapid else DEFAULT_REPLIES
    body, replies, interval = parse_reply_args(rest_of(text), dflt)

    rep = getattr(msg, "reply", None)
    if rep is None or not getattr(rep, "id", None):
        await say(acct, tid, "send it as a reply: /reply <text> [replies] [loop]")
        return

    ack_now(acct, tid, f"replying x{replies}" + (f" loop {interval}s" if interval else ""))
    quote = await acct.quote_for(tid, rep)
    uid = str(rep.user_id or sender)
    task = SwipeTask(
        acct=acct, thread_id=int(tid), target_id=uid, target_name=uid,
        per_message=replies, loop_interval=interval or 0.0,
        texts=[body] if body else [], pinned=True, priority=True,
    )
    k = f"{tid}|reply|{rep.id}"
    old = acct.tasks.pop(k, None)
    if old:
        old.stop()
    acct.tasks[k] = task
    acct.active_threads.add(int(tid))
    task.start()
    task.push(quote, quote, force=True)

    log.info("%s reply task thread=%s target=%s item=%s x%s interval=%s rapid=%s text=%r",
             acct.tag, tid, uid, rep.id, replies, interval, acct.rapid, body)


async def cmd_spam(acct, tid, th, names, text, sender, msg):
    body, count, _ = parse_reply_args(rest_of(text), 10)
    if not body:
        await say(acct, tid, "usage: /spam <text> [n]")
        return
    ack_now(acct, tid, f"spam x{count}")
    for _ in range(count):
        watch(send_one(acct, tid, "", None, body, prio=True))


async def cmd_nc(acct, tid, th, text):
    arg = rest_of(text)
    low = arg.lower()
    if low in ("off", "stop", "0"):
        await say(acct, tid, "nc off" if acct.stop_nc(tid) else "no nc here")
        return
    if not is_group(th):
        await say(acct, tid, "nc is for groups")
        return

    if "|" in arg:
        name, _, emo = arg.partition("|")
    else:
        parts = arg.split()
        if len(parts) > 1 and is_emoji_tok(parts[-1]):
            name, emo = " ".join(parts[:-1]), parts[-1]
        else:
            name, emo = arg, ""

    name = name.strip() or title_of_thread(th) or "spam"
    emojis = emoji_list(emo)
    nc = acct.start_nc(tid, name, emojis)
    log.info("%s nc ON thread=%s name=%r emojis=%d rate=%g",
             acct.tag, tid, name, len(emojis), nc.rate)
    await say(acct, tid,
              f"nc ON -> {name!r}\n{len(emojis)} emoji cycling every "
              f"{NC_EMOJI_SECS:g}s at {nc.rate:g} writes/s\n"
              f"runs until /stop")


async def cmd_rapid(acct, tid, text):
    arg = rest_of(text).lower()
    if arg in ("on", "1", "yes", "true"):
        want = True
    elif arg in ("off", "0", "no", "false"):
        want = False
    elif arg == "":
        want = not acct.rapid
    else:
        await say(acct, tid, "usage: /rapid [on|off]")
        return

    acct.apply_rapid(want)
    log.info("%s rapid=%s", acct.tag, acct.rapid)
    if acct.rapid:
        await say(acct, tid,
                  f"rapid text ON\nburst {RAPID_BURST} | default x{RAPID_REPLIES} | "
                  f"no stagger")
    else:
        await say(acct, tid,
                  f"rapid text OFF\nburst {BURST} | default x{DEFAULT_REPLIES}")


async def cmd_react(acct, tid, text):
    arg = rest_of(text)
    low = arg.lower()

    if low in ("on", "1", "yes", "true"):
        acct.apply_react(on=True)
    elif low in ("off", "0", "no", "false"):
        acct.apply_react(on=False)
    elif arg:
        acct.apply_react(on=True, emoji=arg)
    else:
        acct.apply_react(on=not acct.react)

    log.info("%s react=%s emoji=%s", acct.tag, acct.react, acct.emoji)
    if acct.react:
        await say(acct, tid, f"reactions ON - will react {acct.emoji} to every reply")
    else:
        await say(acct, tid, "reactions OFF")


async def cmd_proxy(acct, tid, text):
    global PROXY
    arg = rest_of(text).strip()
    low = arg.lower()

    if not arg:
        await say(acct, tid, f"proxy {mask_proxy(PROXY)}"
                  + ("" if PROXY else " - /proxy <url>"))
        return

    PROXY = "" if low in ("off", "none", "0", "clear") else arg.split()[0]
    for a in ACCOUNTS:
        a.apply_proxy(PROXY)
    await say(acct, tid, f"proxy -> {mask_proxy(PROXY)} on {online_count()} account(s)"
                         "\nread brake reset")


async def cmd_speed(acct, tid, text):
    arg = rest_of(text).lower()
    if arg in ("max", "reset", "base"):
        acct.limiter.set_rps(MAX_RPS)
    elif re.fullmatch(r"\d{1,3}(\.\d+)?", arg):
        acct.limiter.set_rps(float(arg))
    else:
        await say(acct, tid, f"usage: /speed <rps|max> (now {acct.limiter.rps:.1f})")
        return
    await say(acct, tid, f"rps now {acct.limiter.rps:.1f} (base {MAX_RPS:.1f})")


async def cmd_sleep(acct, tid, text):
    arg = rest_of(text)
    secs = float(arg) if re.fullmatch(r"\d{1,4}(\.\d+)?", arg) else 60.0
    acct.paused_until = time.monotonic() + secs
    await say(acct, tid, f"paused {secs:.0f}s")


async def cmd_wake(acct, tid):
    acct.paused_until = 0.0
    acct.strikes = 0
    acct.limiter.set_rps(MAX_RPS)
    await say(acct, tid, "awake, rps reset")


async def cmd_owner(acct, tid, text):
    parts = text.split(None, 2)
    action = parts[1].lower() if len(parts) > 1 else "list"
    args = parts[2] if len(parts) > 2 else ""

    if action in ("list", "ls"):
        rows = sorted(OWNERS)
        if rows:
            await say(acct, tid, "owners:\n" + "\n".join("@" + r for r in rows))
        else:
            await say(acct, tid, "no extra owners")
        return

    if action not in ("add", "del", "remove", "rm"):
        await say(acct, tid, "usage: /owner list | /owner add <user>[,<user>] | /owner del <user>")
        return

    names = [n for n in (norm_name(x) for x in re.split(r"[;,\s]+", args)) if n]
    if not names:
        await say(acct, tid, "usage: /owner add <username>[,<username>]")
        return

    if action == "add":
        OWNERS.update(names)
    else:
        OWNERS.difference_update(names)
    save_owners()
    await say(acct, tid, ("added: " if action == "add" else "removed: ")
              + ", ".join("@" + n for n in names))


async def cmd_accounts(acct, tid):
    rows = [f"{BOT_NAME} - {online_count()}/{len(ACCOUNTS)} online"]
    for a in ACCOUNTS:
        state = "online" if a.online else "offline"
        mark = "*" if a is acct else " "
        rows.append(f"{mark}{a.alias}. @{a.username or '?'} {state} "
                    f"rapid={'on' if a.rapid else 'off'} "
                    f"react={(a.emoji if a.react else 'off')} "
                    f"ghost={'on' if a.ghost else 'off'} "
                    f"proxy={mask_proxy(a.proxy)} "
                    f"rps={a.limiter.rps:.0f} locks={len(a.locks)} "
                    f"nc={len(a.namespam)} tasks={len(a.tasks)} sent={a.sent} "
                    f"failed={a.failed} dropped={a.dropped}")
    if PENDING:
        rows.append("pending: " + ", ".join("@" + u for u in PENDING))
    await say(acct, tid, "\n".join(rows))


async def cmd_status(acct, tid):
    head = (f"{BOT_TAG} | rapid {'on' if acct.rapid else 'off'} | "
            f"burst {acct.gate.limit} | rps {acct.limiter.rps:.1f} | "
            f"cooldown {COOLDOWN.remain():.1f}s | read {READ.penalty:.0f}s | "
            f"proxy {mask_proxy(acct.proxy)} | "
            f"threadsends {THREAD_SENDS} | react {acct.emoji if acct.react else 'off'}")
    mine = []
    for v in acct.tasks.values():
        if v.thread_id != tid:
            continue
        row = (f"@{v.target_name} x{v.per_message}"
               + (f" gap {v.loop_interval}s" if v.loop_interval else "")
               + (" endless" if v.self_driven else "")
               + (" pinned" if v.pinned else "")
               + (f" [{v.mode}]" if v.mode != "basic" else "")
               + f" queued {v.queue.qsize() if v.queue else 0}"
               + f" busy {v.inflight}")
        mine.append(row)
    lock = acct.locks.get(int(tid))
    if lock:
        mine.append(f"namelock {lock.name!r} every {lock.interval}s hits {lock.hits}")
    nc = acct.namespam.get(int(tid))
    if nc:
        mine.append(f"nc {nc.name!r} {nc.rate:g}/s emoji {nc.emojis[nc.idx]} "
                    f"hits {nc.hits} fails {nc.fails} unstoppable")
    window = acct._window.get(int(tid))
    if window:
        mine.append(f"watch window {window}")
    await say(acct, tid, head + "\n" + ("\n".join(mine) if mine else "nothing running"))


async def cmd_as(acct, tid, th, names, text, sender, msg, mine):
    rest = rest_of(text)
    key, _, sub = rest.partition(" ")
    target = find_account(key)
    if target is None:
        await say(acct, tid, f"unknown account {key!r} - /accounts")
        return
    if not sub.strip().startswith("/"):
        await say(acct, tid, "usage: /as <username|#> /command ...")
        return
    await handle_command(target, tid, th, names, sub.strip(), sender, msg, mine)


# ---------- account lifecycle commands ----------
async def cmd_login(acct, tid, text, msg=None):
    raw = rest_of(text)
    if not raw:
        await say(acct, tid, "usage: /login <sessionid or cookie json>")
        return
    if online_count() >= MAX_ACCOUNTS:
        await say(acct, tid, f"account cap reached ({MAX_ACCOUNTS})")
        return
    sid = sid_from_blob(raw)
    if not sid:
        await say(acct, tid, "could not read a sessionid from that")
        return

    idx = next_index()
    new = Account(idx, STORE.legacy_slot(idx), sid, "")
    ACCOUNTS.append(new)
    BY_ALIAS[new.alias] = new
    ok = await new.login()
    if not ok:
        await new.shutdown()
        ACCOUNTS.remove(new)
        BY_ALIAS.pop(new.alias, None)
        await say(acct, tid, "login failed - dead or malformed sessionid")
        return

    dup = BY_NAME.get(new.username)
    if dup is not None and dup is not new and dup.online:
        await new.shutdown()
        ACCOUNTS.remove(new)
        BY_ALIAS.pop(new.alias, None)
        await say(acct, tid, f"@{new.username} is already logged in as #{dup.alias}")
        return

    BY_NAME[new.username] = new
    new.spawn_loops()
    await say(acct, tid, f"logged in @{new.username} as #{new.alias} "
                         f"({online_count()} online)")

    if UNSEND_LOGIN and msg is not None:
        try:
            await acct._run(acct.client.direct_message_unsend, str(msg.id))
        except Exception:
            pass


async def cmd_pw(acct, tid, text, msg=None):
    parts = rest_of(text).split(None, 1)
    if len(parts) < 2:
        await say(acct, tid, "usage: /pw <username> <password>")
        return
    mid = str(getattr(msg, "id", "") or "")
    watch(password_login(acct, tid, parts[0], parts[1], mid))


async def cmd_code(acct, tid, text):
    toks = rest_of(text).split()
    if not toks:
        await say(acct, tid, "usage: /code <code>  or  /code <user> <code>")
        return
    code = toks[-1]
    who = norm_name(toks[0]) if len(toks) > 1 else ""
    if who:
        pend = PENDING.get(who)
    elif len(PENDING) == 1:
        pend = next(iter(PENDING.values()))
    else:
        pend = None
    if pend is None:
        await say(acct, tid, "no pending login" if not PENDING
                  else "several pending - use /code <user> <code>")
        return
    pend.supply(code)
    await say(acct, tid, f"code sent for @{pend.username}")


async def cmd_cancel(acct, tid, text):
    who = norm_name(rest_of(text))
    targets = [PENDING[who]] if who in PENDING else list(PENDING.values())
    if not targets:
        await say(acct, tid, "nothing pending")
        return
    for p in targets:
        p.cancel()
    await say(acct, tid, "cancelled " + ", ".join("@" + p.username for p in targets))


async def cmd_logout(acct, tid, text, msg=None):
    parts = rest_of(text).split()
    hard = bool(parts) and parts[0].lower() == "hard"
    key = parts[1] if hard and len(parts) > 1 else (parts[0] if parts else "")

    targets = list(ACCOUNTS) if key.lower() == "all" else (
        [find_account(key)] if key else [acct])
    targets = [t for t in targets if t is not None]
    if not targets:
        await say(acct, tid, "usage: /logout [#|user|all]  |  /logout hard [#|user]")
        return

    done, files = [], []
    for t in targets:
        files.append((t.viewer_id, t.slot_file))
        t.stop_tasks(None)
        await t.shutdown()
        BY_NAME.pop(t.username, None)
        BY_ALIAS.pop(t.alias, None)
        if t in ACCOUNTS:
            ACCOUNTS.remove(t)
        SELF_IDS.discard(t.viewer_id)
        done.append("@" + (t.username or t.alias))

    if hard:
        for uid, _slot in files:
            if uid:
                STORE.forget(uid)

    await say(acct, tid, ("logged out and wiped: " if hard else "logged out: ")
              + ", ".join(done))


async def cmd_save(acct, tid):
    for a in ACCOUNTS:
        if a.online:
            await a.dump(force=True)
    await say(acct, tid, f"saved {online_count()} session(s)")


async def cmd_relogin(acct, tid):
    ok = await acct.relogin()
    await say(acct, tid, "relogin ok" if ok else "relogin failed")


# ---------- group control ----------
async def cmd_namelock(acct, tid, th, text):
    arg = rest_of(text)
    low = arg.lower()
    if low in ("off", "stop", "0", "unlock"):
        ok = acct.unlock_thread(tid)
        await say(acct, tid, "namelock off" if ok else "no lock here")
        return
    if not is_group(th):
        await say(acct, tid, "namelock is for groups (use /rename in a DM)")
        return

    interval = 0.0
    m = re.match(r"^(.*?)\s+(\d{1,3}(?:\.\d+)?)$", arg)
    if m and m.group(1).strip():
        arg = m.group(1).strip()
        interval = float(m.group(2))

    # nc outranks a lock: retarget it instead of fighting at 4 writes a second
    nc = acct.namespam.get(int(tid))
    if nc is not None and nc.running:
        if arg:
            nc.name = arg
            nc.fails = 0
        await say(acct, tid, f"nc retargeted -> {nc.name!r} (nc keeps running)")
        return

    if arg:
        name = arg
        try:
            await acct.set_title(tid, name, title_of_thread(th))
        except Exception as e:
            await say(acct, tid, f"rename failed: {e}")
            return
    else:
        name = title_of_thread(th)
        if not name:
            try:
                name = await acct.title_of(tid)
            except Exception:
                name = ""
        if not name:
            await say(acct, tid, "could not read the title - pass one explicitly")
            return

    lock = acct.lock_thread(tid, name, interval)
    await say(acct, tid, f"namelock ON -> {name!r} every {lock.interval}s")


async def cmd_rename(acct, tid, th, text):
    name = rest_of(text)
    if not name:
        await say(acct, tid, f"title: {title_of_thread(th) or '(empty)'}")
        return
    nc = acct.namespam.get(int(tid))
    if nc is not None and nc.running:
        nc.name = name
        nc.fails = 0
        await say(acct, tid, f"nc retargeted -> {name!r}")
        return
    try:
        await acct.set_title(tid, name, title_of_thread(th))
    except Exception as e:
        await say(acct, tid, f"rename failed: {e}")
        return
    lock = acct.locks.get(int(tid))
    if lock:
        lock.name = name
        await say(acct, tid, f"renamed and relocked -> {name!r}")
    else:
        await say(acct, tid, f"renamed -> {name!r}")


async def cmd_kick(acct, tid, th, text):
    names = participants(th)
    pairs = await acct.resolve_pairs(th, tid, names, rest_of(text).split(","))
    if not pairs:
        await say(acct, tid, "usage: /kick @user[,@user]")
        return
    uids = [uid for _t, uid, _n in pairs]
    try:
        await acct._run(acct.client.direct_thread_remove_users, int(tid), uids)
    except Exception as e:
        await say(acct, tid, f"kick failed: {e}")
        return
    await say(acct, tid, "kicked " + ", ".join("@" + n for _t, _u, n in pairs))


async def cmd_add(acct, tid, th, text):
    uids = []
    for tok in re.split(r"[,\s]+", rest_of(text)):
        tok = clean_token(tok)
        if not tok:
            continue
        uid = await acct.uid_of(tok)
        if uid:
            uids.append(uid)
    if not uids:
        await say(acct, tid, "usage: /add @user[,@user]")
        return
    try:
        await acct._run(acct.client.direct_thread_add_users, int(tid), uids)
    except Exception as e:
        await say(acct, tid, f"add failed: {e}")
        return
    await say(acct, tid, f"added {len(uids)}")


async def cmd_tagall(acct, tid, th, text):
    body = rest_of(text)
    names = participants(th)
    tags = ["@" + n for u, n in names.items() if n and u != acct.viewer_id]
    if not tags:
        await say(acct, tid, "no members to tag")
        return
    chunks = [tags[i:i + TAG_CHUNK] for i in range(0, len(tags), TAG_CHUNK)]
    await say(acct, tid, f"tagging {len(tags)} in {len(chunks)}")
    for chunk in chunks:
        await say(acct, tid, " ".join(chunk) + ("\n" + body if body else ""))
        await asyncio.sleep(0.25)


async def cmd_leave(acct, tid):
    acct.stop_nc(tid)
    try:
        await acct._run(acct.client.direct_thread_leave, int(tid))
    except Exception as e:
        await say(acct, tid, f"leave failed: {e}")


async def cmd_nuke(acct, tid):
    acct.stop_nc(tid)
    n = acct.stop_tasks(tid)
    await say(acct, tid, f"stopped {n}, leaving")
    try:
        await acct._run(acct.client.direct_thread_leave, int(tid))
    except Exception as e:
        await say(acct, tid, f"leave failed: {e}")


# ---------- lurk / forensics ----------
async def cmd_snipe(acct, tid, text):
    arg = rest_of(text)
    n = min(max(int(arg), 1), SNIPE_MAX) if arg.isdigit() else 5
    buf = acct.snipes.get(int(tid)) or deque()
    if not buf:
        await say(acct, tid, "nothing sniped here yet")
        return
    rows = [f"{who}: {body[:120]}" for who, body in list(buf)[-n:]]
    await say(acct, tid, "sniped:\n" + "\n".join(rows))


async def cmd_seen(acct, tid):
    await acct.mark_seen(tid)
    await say(acct, tid, "seen")


async def cmd_ghost(acct, tid, text):
    arg = rest_of(text).lower()
    if arg in ("on", "1", "yes", "true"):
        acct.apply_flags(ghost=True)
    elif arg in ("off", "0", "no", "false"):
        acct.apply_flags(ghost=False)
    elif arg == "":
        acct.apply_flags(ghost=not acct.ghost)
    else:
        await say(acct, tid, "usage: /ghost [on|off]")
        return
    await say(acct, tid, f"ghost {'ON' if acct.ghost else 'off'}")


async def cmd_typing(acct, tid, text):
    arg = rest_of(text).lower()
    if arg in ("on", "1", "yes", "true"):
        acct.apply_flags(typing=True)
    elif arg in ("off", "0", "no", "false"):
        acct.apply_flags(typing=False)
    elif arg == "":
        acct.apply_flags(typing=not acct.typing)
    else:
        await say(acct, tid, "usage: /typing [on|off]")
        return
    if acct.typing:
        await acct.typing_on(tid)
    await say(acct, tid, f"typing {'ON' if acct.typing else 'off'}")


async def cmd_diag(acct, tid):
    await say(acct, tid, "\n".join([
        f"proxy {mask_proxy(acct.proxy)}",
        f"uuid {getattr(acct.client, 'uuid', '?')}",
        f"read fails {READ.fails} penalty {READ.penalty:.0f}s (shared)",
        f"poll {POLL_INTERVAL:.2f}s hot {HOT_POLL:.2f}s sweep {FULL_SWEEP:.0f}s",
        f"rps {acct.limiter.rps:.1f} burst {acct.gate.limit}",
        f"last error {READ.last or '-'}",
    ]))


async def cmd_inbox(acct, tid, text):
    arg = rest_of(text)
    n = min(max(int(arg), 1), 20) if arg.isdigit() else 8
    try:
        threads = await acct._run(acct.client.direct_threads, n,
                                  thread_message_limit=1, full=False)
    except TypeError:
        try:
            threads = await acct._run(acct.client.direct_threads, n)
        except Exception as e:
            await say(acct, tid, f"inbox failed: {e}")
            return
    rows = []
    for th in (threads or []):
        who = ", ".join(u for u in participants(th).values() if u)[:40] or "?"
        last = ""
        if th.messages:
            last = msg_text(th.messages[0])[:40]
        rows.append(f"{th.id} | {title_of_thread(th) or who} | {last}")
    await say(acct, tid, "\n".join(rows) or "inbox empty")


async def cmd_dump(acct, tid, th):
    names = participants(th)
    rows = [f"thread {tid}",
            f"group {is_group(th)}",
            f"title {title_of_thread(th) or '-'}",
            f"members {len(names)}",
            f"watch window {acct.window_for(int(tid))}",
            "users " + ", ".join(f"{u}:{n}" for u, n in list(names.items())[:20])]
    await say(acct, tid, "\n".join(rows))


async def cmd_whois(acct, tid, text):
    toks = rest_of(text).split()
    tok = clean_token(toks[0]) if toks else ""
    if not tok:
        await say(acct, tid, "usage: /whois @user")
        return
    try:
        info = await acct._run(acct.client.user_info_by_username, tok)
    except Exception as e:
        await say(acct, tid, f"lookup failed: {e}")
        return
    await say(acct, tid,
              f"@{getattr(info, 'username', tok)}\n"
              f"pk {getattr(info, 'pk', '?')}\n"
              f"name {getattr(info, 'full_name', '') or '-'}\n"
              f"followers {getattr(info, 'follower_count', '?')}\n"
              f"private {getattr(info, 'is_private', '?')}")


async def cmd_ping(acct, tid):
    t0 = time.monotonic()
    try:
        await acct._run(acct.client.account_info)
        ms = (time.monotonic() - t0) * 1000
        await say(acct, tid, f"pong {ms:.0f} ms")
    except Exception as e:
        await say(acct, tid, f"ping failed: {e}")


async def cmd_stats(acct, tid):
    sent = sum(a.sent for a in ACCOUNTS)
    dropped = sum(a.dropped for a in ACCOUNTS)
    failed = sum(a.failed for a in ACCOUNTS)
    tasks = sum(len(a.tasks) for a in ACCOUNTS)
    await say(acct, tid,
              f"{BOT_TAG} | online {online_count()}/{len(ACCOUNTS)}\n"
              f"sent {sent} failed {failed} dropped {dropped}\n"
              f"tasks {tasks} cooldown {COOLDOWN.remain():.1f}s read {READ.penalty:.0f}s")


async def cmd_uptime(acct, tid):
    secs = int(time.time() - START_TS)
    await say(acct, tid, f"up {secs // 3600}h {(secs % 3600) // 60}m {secs % 60}s")


# ---------- unsend / purge ----------
async def cmd_unsend(acct, tid, text):
    arg = rest_of(text)
    n = min(max(int(arg), 1), 50) if arg.isdigit() else 10
    try:
        th = await acct._thread_history(tid, n * 3)
    except Exception as e:
        await say(acct, tid, f"history failed: {e}")
        return
    mine = [m for m in (th.messages or [])
            if getattr(m, "is_sent_by_viewer", False) or is_self(str(m.user_id or ""))]
    mine = mine[:n]
    if not mine:
        await say(acct, tid, "nothing of mine to unsend")
        return
    done = 0
    for m in mine:
        try:
            await acct._run(acct.client.direct_message_unsend, str(m.id))
            done += 1
            await asyncio.sleep(0.25)
        except Exception as e:
            log.debug("%s unsend %s failed: %s", acct.tag, m.id, e)
    await say(acct, tid, f"unsent {done}/{len(mine)}")


async def cmd_purge(acct, tid, text):
    arg = rest_of(text)
    n = min(max(int(arg), 1), PURGE_MAX) if arg.isdigit() else 30
    await say(acct, tid, f"purging up to {n}")
    try:
        th = await acct._thread_history(tid, n * 3)
    except Exception as e:
        await say(acct, tid, f"history failed: {e}")
        return
    mine = [m for m in (th.messages or [])
            if getattr(m, "is_sent_by_viewer", False) or is_self(str(m.user_id or ""))]
    done = 0
    for m in mine[:n]:
        try:
            await acct._run(acct.client.direct_message_unsend, str(m.id))
            done += 1
        except Exception:
            pass
        await asyncio.sleep(0.3)
    await say(acct, tid, f"purged {done}")


async def handle_command(acct, tid, th, names, text, sender, msg, mine) -> bool:
    """Returns True when the message was consumed as a command."""
    if not (mine or names.get(sender, "").lower() in OWNERS):
        return False

    cmd = text.strip().split()[0].lower()
    try:
        if cmd in ("/swipe", "/s"):
            await cmd_swipe(acct, tid, th, names, text, sender, msg)
        elif cmd in ("/big", "/bigspam"):
            await cmd_big(acct, tid, th, names, text, sender, msg)
        elif cmd in ("/swipt", "/swipetext"):
            await cmd_swipt(acct, tid, th, names, text, sender, msg)
        elif cmd in ("/reply", "/r"):
            await cmd_reply(acct, tid, th, names, text, sender, msg)
        elif cmd in ("/spam", "/flood"):
            await cmd_spam(acct, tid, th, names, text, sender, msg)
        elif cmd in ("/nc", "/namespam", "/title"):
            await cmd_nc(acct, tid, th, text)
        elif cmd in ("/rapid", "/mode"):
            await cmd_rapid(acct, tid, text)
        elif cmd in ("/react", "/emoji"):
            await cmd_react(acct, tid, text)
        elif cmd == "/proxy":
            await cmd_proxy(acct, tid, text)
        elif cmd == "/speed":
            await cmd_speed(acct, tid, text)
        elif cmd == "/sleep":
            await cmd_sleep(acct, tid, text)
        elif cmd == "/wake":
            await cmd_wake(acct, tid)
        elif cmd == "/owner":
            await cmd_owner(acct, tid, text)
        elif cmd == "/accounts":
            await cmd_accounts(acct, tid)
        elif cmd in ("/as", "/on"):
            await cmd_as(acct, tid, th, names, text, sender, msg, mine)
        elif cmd == "/login":
            await cmd_login(acct, tid, text, msg)
        elif cmd in ("/pw", "/pass", "/pwd", "/addpw"):
            await cmd_pw(acct, tid, text, msg)
        elif cmd in ("/code", "/2fa", "/otp"):
            await cmd_code(acct, tid, text)
        elif cmd == "/cancel":
            await cmd_cancel(acct, tid, text)
        elif cmd == "/logout":
            await cmd_logout(acct, tid, text, msg)
        elif cmd == "/save":
            await cmd_save(acct, tid)
        elif cmd == "/relogin":
            await cmd_relogin(acct, tid)
        elif cmd in ("/namelock", "/setname", "/lockname"):
            await cmd_namelock(acct, tid, th, text)
        elif cmd in ("/unlock", "/unlockname"):
            # nc is unstoppable here: /unlock only drops a namelock
            await say(acct, tid, "namelock off" if acct.unlock_thread(tid) else "no lock here")
        elif cmd == "/rename":
            await cmd_rename(acct, tid, th, text)
        elif cmd == "/kick":
            await cmd_kick(acct, tid, th, text)
        elif cmd == "/add":
            await cmd_add(acct, tid, th, text)
        elif cmd == "/tagall":
            await cmd_tagall(acct, tid, th, text)
        elif cmd == "/leave":
            await cmd_leave(acct, tid)
        elif cmd == "/nuke":
            await cmd_nuke(acct, tid)
        elif cmd == "/snipe":
            await cmd_snipe(acct, tid, text)
        elif cmd == "/seen":
            await cmd_seen(acct, tid)
        elif cmd == "/ghost":
            await cmd_ghost(acct, tid, text)
        elif cmd == "/typing":
            await cmd_typing(acct, tid, text)
        elif cmd == "/inbox":
            await cmd_inbox(acct, tid, text)
        elif cmd == "/dump":
            await cmd_dump(acct, tid, th)
        elif cmd == "/whois":
            await cmd_whois(acct, tid, text)
        elif cmd == "/ping":
            await cmd_ping(acct, tid)
        elif cmd == "/diag":
            await cmd_diag(acct, tid)
        elif cmd == "/stats":
            await cmd_stats(acct, tid)
        elif cmd == "/uptime":
            await cmd_uptime(acct, tid)
        elif cmd == "/unsend":
            await cmd_unsend(acct, tid, text)
        elif cmd == "/purge":
            await cmd_purge(acct, tid, text)
        elif cmd == "/stop":
            arg = rest_of(text).lower()
            if arg == "all":
                n = sum(a.stop_tasks(None) for a in ACCOUNTS)
                nc = sum(a.stop_all_nc() for a in ACCOUNTS)
                await say(acct, tid, f"stopped {n}, nc off {nc}")
            else:
                nc = 1 if acct.stop_nc(tid) else 0
                await say(acct, tid, f"stopped {acct.stop_tasks(tid)}"
                          + (", nc off" if nc else ""))
        elif cmd == "/status":
            await cmd_status(acct, tid)
        elif cmd in ("/help", "/start", "/sammy"):
            await say(acct, tid, HELP)
        else:
            await say(acct, tid, f"unknown command {cmd} - /help")
            return False
        return True
    except Exception as e:
        log.exception("%s command %s failed: %s", acct.tag, cmd, e)
        await say(acct, tid, f"error: {e}")
        return True


# ----------------------------- LOGIN INPUT ----------------------------------
def collect_credentials():
    creds = []
    argv = sys.argv[1:]
    i = 0
    while i < len(argv):
        a = argv[i]
        if a in ("--sessionid", "--sid") and i + 1 < len(argv):
            creds.append((argv[i + 1].strip(), ""))
            i += 2
            continue
        if a.startswith("--sessionid="):
            creds.append((a.split("=", 1)[1].strip(), ""))
        elif a in ("--cookies-file", "--cookies") and i + 1 < len(argv):
            creds.append(("", argv[i + 1]))
            i += 2
            continue
        elif a.startswith("--cookies-file="):
            creds.append(("", a.split("=", 1)[1]))
        elif a in ("--sessions-file", "--sessions") and i + 1 < len(argv):
            try:
                with open(argv[i + 1], "r", encoding="utf-8") as fh:
                    for line in fh:
                        line = line.strip()
                        if not line or line.startswith("#"):
                            continue
                        if line.startswith("cookie:"):
                            creds.append(("", line.split(":", 1)[1].strip()))
                        else:
                            creds.append((line, ""))
            except Exception as e:
                log.error("sessions file %s unreadable: %s", argv[i + 1], e)
            i += 2
            continue
        i += 1

    env = os.getenv("IG_SESSIONIDS", "")
    if env:
        creds += [(x.strip(), "") for x in re.split(r"[,\s]+", env) if x.strip()]
    if os.getenv("IG_SESSIONID"):
        creds.append((os.getenv("IG_SESSIONID").strip(), ""))

    if "--ask" in sys.argv:
        print("paste sessionid or path to a cookies file, one per line, "
              "blank line to finish")
        while True:
            try:
                line = input("> ").strip()
            except EOFError:
                break
            if not line:
                break
            creds.append(("", line) if os.path.exists(line) else (line, ""))

    out, seen = [], set()
    for sid, cf in creds:
        key = hashlib.sha1((sid or cf).encode()).hexdigest()
        if not (sid or cf) or key in seen:
            continue
        seen.add(key)
        out.append((sid, cf))
    return out


def startup_password_login():
    user = os.getenv("IG_USER", "").strip()
    pw = os.getenv("IG_PASSWORD", "").strip()
    return (user, pw) if user and pw else ("", "")


# ----------------------------- MAIN -----------------------------------------
async def main():
    global STOP, global_limiter, COOLDOWN, LOOP
    STOP = asyncio.Event()
    COOLDOWN = Cooldown()
    LOOP = asyncio.get_running_loop()
    global_limiter = RateLimiter(GLOBAL_RPS) if GLOBAL_RPS > 0 else None

    log.info("%s v%s starting | instagrapi %s | mode=%s burst=%d rapid=%d "
             "parallel=%d threadsends=%d retries=%d big=%dx gap=%s split=%d "
             "poll=%.2fs hot=%.2fs watch=%d-%d pollworkers=%d cmd=%.2fs/%d "
             "nc=%g/s save=%.0fs acks=%s react=%s py=%s",
             BOT_NAME, BOT_VER, VERSION,
             "TURBO" if TURBO else ("FAST" if FAST else "normal"), BURST,
             RAPID_BURST, PARALLEL_BURSTS, THREAD_SENDS, RETRIES, BIG_REPLIES,
             BIG_INTERVAL, BIG_MAX, POLL_INTERVAL, HOT_POLL, WATCH_MSGS,
             WATCH_MAX, POLL_WORKERS, CMD_POLL, CMD_WORKERS, NC_RATE,
             SESSION_SAVE, "on" if ACK else "off",
             REACT_EMOJI if REACT_DEFAULT else "off", sys.version.split()[0])
    log.info("proxy: %s (armed before the first request)", mask_proxy(PROXY))

    if DirectMessage is None:
        log.warning("this instagrapi build has no DirectMessage type - "
                    "replies will not quote. python -m pip install -U instagrapi")
    if SendAttribution is None:
        log.info("no SendAttribution enum in instagrapi %s - using raw string", VERSION)
    if not hasattr(Client, "direct_send_reaction") and not hasattr(Client, "direct_react"):
        log.warning("no reaction method in this instagrapi build - reactions disabled")
        globals()["REACT_DEFAULT"] = False
    if not any(hasattr(Client, n) for n in
               ("direct_thread_edit_title", "direct_thread_update_title",
                "direct_thread_rename")):
        log.warning("no title edit method in this instagrapi build - namelock and /nc off")
    if TwoFactorRequired is _Never:
        log.warning("no TwoFactorRequired in this build - /pw cannot do 2FA")
    if BIG_MAX > 1000:
        log.info("BIG_MAX=%d is above Instagram's 1000-unit limit", BIG_MAX)

    STORE.prepare()
    creds = collect_credentials()
    pw_user, pw_pass = startup_password_login()

    if creds:
        log.info("%d account(s) - sessions saved under %s/", len(creds), USERS_DIR)
        for i, (sid, cf) in enumerate(creds):
            acct = Account(i, STORE.legacy_slot(i), sid, cf)
            ACCOUNTS.append(acct)
            BY_ALIAS[acct.alias] = acct
    elif not pw_user:
        slots = STORE.candidates()
        if not slots:
            log.error("no credentials and no saved sessions - pass --sessionid once")
            return
        log.info("no credentials given - resuming %d stored session(s)", len(slots))
        for i, p in enumerate(slots):
            acct = Account(i, p)
            ACCOUNTS.append(acct)
            BY_ALIAS[acct.alias] = acct
        if PROXY:
            for a in ACCOUNTS:
                a.arm_proxy()
            log.info("proxy armed on %d stored session(s)", len(ACCOUNTS))

    mute_noisy()
    log.info("owners loaded: %d (%s)", len(OWNERS), ", ".join(sorted(OWNERS)) or "none")

    for a in ACCOUNTS:
        if await a.login():
            if a.username in BY_NAME:
                log.warning("duplicate account @%s - last one wins", a.username)
            BY_NAME[a.username] = a
        else:
            log.error("%s not logged in", a.tag)
        await asyncio.sleep(0.1)

    if pw_user:
        idx = next_index()
        new = Account(idx, STORE.legacy_slot(idx))
        new.username = pw_user
        pend = PendingAuth(username=pw_user, password=pw_pass, acct=new,
                           thread_id=0)
        new.client.challenge_code_handler = challenge_handler(pend)
        ACCOUNTS.append(new)
        BY_ALIAS[new.alias] = new
        code = os.getenv("IG_VERIFICATION", "").strip()
        if code:
            pend.code = code
        log.info("password login for @%s", pw_user)
        try:
            res = await new._run(_pw_login_sync, new, pw_user, pw_pass, pend)
            if res == "ok":
                info = await new._run(new.client.account_info)
                await new.finalize(info)
                BY_NAME[new.username] = new
                log.info("sessionid %s", new._sid())
            else:
                log.error("password login failed: %s", _pw_reason(res))
                await new.shutdown()
                ACCOUNTS.remove(new)
                BY_ALIAS.pop(new.alias, None)
        except Exception as e:
            log.error("password login crashed: %s", e)

    mute_noisy()

    live = [a for a in ACCOUNTS if a.online]
    if not live:
        log.error("nothing online - exiting")
        return
    log.info("online: %s", ", ".join(a.tag for a in live))

    for a in live:
        a.spawn_loops()

    await STOP.wait()
    await asyncio.gather(*(a.shutdown() for a in ACCOUNTS), return_exceptions=True)


def run():
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)

    def shutdown(*_):
        if STOP is None or STOP.is_set():
            return
        log.info("shutting down")
        loop.call_soon_threadsafe(STOP.set)

    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, shutdown)
        except (NotImplementedError, AttributeError):
            try:
                signal.signal(sig, shutdown)
            except Exception:
                pass

    try:
        loop.run_until_complete(main())
    finally:
        try:
            loop.run_until_complete(asyncio.sleep(0.05))
            loop.run_until_complete(asyncio.shutdown_asyncgens())
        except Exception:
            pass
        loop.close()


# ----------------------------- WEB ENTRY ------------------------------------
_BOOT_LOCK = threading.Lock()
_BOOTED = False


def boot():
    """Start the bot loop in a daemon thread, exactly once."""
    global _BOOTED
    with _BOOT_LOCK:
        if _BOOTED:
            return
        _BOOTED = True
    threading.Thread(target=run, name="bot", daemon=True).start()


class _Health(BaseHTTPRequestHandler):
    server_version = f"{BOT_TAG}/{BOT_VER}"

    def _reply(self, code, body):
        self.send_response(code)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def do_GET(self):
        if self.path.split("?")[0] in ("/", "/health", "/healthz", "/ping"):
            self._reply(200, b"ok")
        else:
            self._reply(404, b"nope")

    do_HEAD = do_GET

    def log_message(self, fmt, *args):
        if DEBUG:
            log.info("health %s", fmt % args)


def app(environ, start_response):
    """WSGI shim so `gunicorn app:app` also works."""
    path = environ.get("PATH_INFO", "/")
    if path in ("/", "/health", "/healthz", "/ping"):
        body = b"ok"
        start_response("200 OK", [("Content-Type", "text/plain"),
                                  ("Content-Length", str(len(body)))])
        return [body]
    body = b"nope"
    start_response("404 Not Found", [("Content-Type", "text/plain"),
                                     ("Content-Length", str(len(body)))])
    return [body]


def serve(port: int):
    httpd = ThreadingHTTPServer(("0.0.0.0", port), _Health)
    log.info("health server on :%d", port)
    httpd.serve_forever()


if __name__ == "__main__":
    port = os.getenv("PORT", "").strip()
    if port.isdigit():
        boot()
        serve(int(port))
    else:
        run()
elif __name__ != "__main__":
    boot()