"""
Real TV — Telugu News Competitor Analytics
------------------------------------------
Two layers in one app:

TODAY LAYER (midnight-to-midnight IST):
  • Today's feed        — every video posted since 00:00 IST today
  • Performance board    — those videos ranked by velocity (attention/hour)
  • Live per channel     — count of live videos now / started today

ANALYTICS LAYER (rolling window of recent uploads per channel):
  • Leaderboard          — who's winning: subs, reach, output, engagement
  • Content intelligence — what works: top videos, hot title keywords,
                           Shorts vs long-form, best posting times
  • Real TV scorecard    — your channel benchmarked against the field

All competitor numbers are PUBLIC data (views, likes, comments, counts).
Private metrics (watch-time, retention, demographics) are only available
for your own channel via the YouTube Analytics API — a clean later upgrade.

Deploy on Streamlit Community Cloud. API key lives in Secrets, not here.
"""

from datetime import datetime, timezone, timedelta
import re
import requests
import pandas as pd
import streamlit as st
# ─────────────────────────────────────────────────────────────────────────────
# PASSWORD GATE  —  paste this block into EACH app right AFTER the imports
# (after `import streamlit as st`) and BEFORE any other st.* calls.
#
# Then add ONE line to your Streamlit Secrets (Settings → Secrets):
#     APP_PASSWORD = "choose-a-shared-password"
#
# Everyone on the team uses this one shared password. To change it, just
# edit the Secret — no code change, no redeploy of code needed.
# ─────────────────────────────────────────────────────────────────────────────
import streamlit as st  # (already imported in your app; harmless if repeated)


def check_password():
    """Blocks the app until the correct shared password is entered."""
    # If already unlocked this session, let them through.
    if st.session_state.get("_authed"):
        return

    # Read the expected password from Secrets.
    try:
        expected = st.secrets["APP_PASSWORD"]
    except Exception:
        st.error(
            "No app password is set. In Streamlit → Settings → Secrets add:  "
            'APP_PASSWORD = "choose-a-shared-password"'
        )
        st.stop()

    st.title("🔒 Real TV — Team Access")
    st.caption("Enter the team password to continue.")
    pw = st.text_input("Password", type="password")
    if st.button("Enter"):
        if pw == expected:
            st.session_state["_authed"] = True
            st.rerun()
        else:
            st.error("Incorrect password. Try again.")
    # Stop the rest of the app from rendering until authed.
    st.stop()


check_password()
# ─────────────────────────────────────────────────────────────────────────────
# everything below this line only runs once the password is correct
# ─────────────────────────────────────────────────────────────────────────────

# ─────────────────────────────────────────────────────────────────────────────
# CONFIG
# ─────────────────────────────────────────────────────────────────────────────
IST = timezone(timedelta(hours=5, minutes=30))

# The label of YOUR channel — used to highlight it in the scorecard.
OWN_LABEL = "Real TV (you)"

CHANNELS = [
    {"label": "Real TV (you)",  "handle": "@realtvtelugunews", "id": None},
    {"label": "TV9 Telugu",     "handle": "@tv9telugu",        "id": "UCPXTXMecYqnRKNdqdVOGSFg"},
    {"label": "NTV Telugu",     "handle": "@ntvteluguofficial","id": "UCumtYpCY26F6Jr3satUgMvA"},
    {"label": "TV5 News",       "handle": "@tv5news",   "id": None},
    {"label": "V6 News",        "handle": "@V6NewsTelugu",           "id": None},
    {"label": "Sakshi TV",      "handle": "@SakshiTV",         "id": None},
    {"label": "ABN Telugu",     "handle": "@abntelugutv",      "id": None},
    {"label": "10TV",           "handle": "@10TVNewsTelugu",   "id": None},
    {"label": "Mahaa News",     "handle": "@mahaanews",        "id": "UCDKjhgRoPF1CQk7HluMz23A"},
    {"label": "ETV Andhra",     "handle": "@etvandhrapradesh", "id": None},
    {"label": "HMTV",           "handle": "@hmtvlive",         "id": "UCNZOrs1QBt8cJnv9ud96qRA"},
    {"label": "SumanTV",       "handle": "@SumanTVChannel",   "id": None},
    {"label": "BigTV telugu live",       "handle": "@BIGTVTeluguLive",   "id": None},
]

BREAKING_KEYWORDS = [
    "బ్రేకింగ్", "బ్రేకింగ", "ప్రత్యేకం", "సంచలనం", "హైలైట్",
    "breaking", "live", "exclusive", "alert", "big news", "urgent",
]

# English stopwords stripped from title-keyword analysis so "hot topics"
# surfaces real subjects, not filler words.
STOPWORDS = {
    "the", "a", "an", "and", "or", "in", "on", "of", "to", "for", "with",
    "at", "by", "from", "is", "are", "was", "were", "be", "this", "that",
    "it", "as", "no", "not", "vs", "ft", "live", "news", "telugu",
    "over", "after", "into", "out", "up", "new", "big",
}

API_BASE = "https://www.googleapis.com/youtube/v3"

# How many recent videos per channel the analytics layer looks at.
ANALYTICS_WINDOW = 50


# ─────────────────────────────────────────────────────────────────────────────
# API KEY
# ─────────────────────────────────────────────────────────────────────────────
def get_api_key() -> str:
    try:
        return st.secrets["YT_API_KEY"]
    except Exception:
        st.error(
            "No API key found. In your Streamlit app go to "
            "**Settings → Secrets** and add a line:  "
            '`YT_API_KEY = "your-key-here"`'
        )
        st.stop()


# ─────────────────────────────────────────────────────────────────────────────
# DATA FETCHING
# ─────────────────────────────────────────────────────────────────────────────
@st.cache_data(ttl=600, show_spinner=False)
def resolve_channel(channel: dict, api_key: str) -> dict | None:
    label = channel["label"]
    params = {"part": "snippet,contentDetails,statistics", "key": api_key}
    if channel.get("id"):
        params["id"] = channel["id"]
    else:
        params["forHandle"] = channel["handle"].lstrip("@")

    r = requests.get(f"{API_BASE}/channels", params=params, timeout=20)
    if r.status_code != 200:
        return {"label": label, "error": r.json().get("error", {}).get("message", r.text)}
    items = r.json().get("items", [])
    if not items:
        hint = channel.get("id") or channel.get("handle")
        return {"label": label, "error": f"not found ({hint}) — fix id/handle in CHANNELS"}
    c = items[0]
    return {
        "label": label,
        "channel_id": c["id"],
        "title": c["snippet"]["title"],
        "uploads_playlist": c["contentDetails"]["relatedPlaylists"]["uploads"],
        "subs": int(c["statistics"].get("subscriberCount", 0)),
        "total_views": int(c["statistics"].get("viewCount", 0)),
        "total_videos": int(c["statistics"].get("videoCount", 0)),
        "error": None,
    }


@st.cache_data(ttl=600, show_spinner=False)
def fetch_recent_uploads(uploads_playlist: str, api_key: str, max_items: int = 15) -> list[str]:
    """Get recent video IDs, paging as needed (playlist returns 50/page)."""
    ids, page_token = [], None
    while len(ids) < max_items:
        params = {
            "part": "contentDetails",
            "playlistId": uploads_playlist,
            "maxResults": min(50, max_items - len(ids)),
            "key": api_key,
        }
        if page_token:
            params["pageToken"] = page_token
        r = requests.get(f"{API_BASE}/playlistItems", params=params, timeout=20)
        if r.status_code != 200:
            break
        data = r.json()
        ids.extend(it["contentDetails"]["videoId"] for it in data.get("items", []))
        page_token = data.get("nextPageToken")
        if not page_token:
            break
    return ids[:max_items]


@st.cache_data(ttl=600, show_spinner=False)
def fetch_video_details(video_ids: list[str], api_key: str) -> list[dict]:
    """Batch-fetch stats + snippet + live status + duration for videos."""
    if not video_ids:
        return []
    out = []
    for i in range(0, len(video_ids), 50):
        chunk = video_ids[i : i + 50]
        r = requests.get(
            f"{API_BASE}/videos",
            params={
                "part": "snippet,statistics,liveStreamingDetails,contentDetails",
                "id": ",".join(chunk),
                "key": api_key,
            },
            timeout=20,
        )
        if r.status_code == 200:
            out.extend(r.json().get("items", []))
    return out


# ─────────────────────────────────────────────────────────────────────────────
# HELPERS
# ─────────────────────────────────────────────────────────────────────────────
def is_breaking(title: str) -> bool:
    t = title.lower()
    return any(k.lower() in t for k in BREAKING_KEYWORDS)


def parse_duration(iso: str) -> int:
    """ISO 8601 duration (PT1M30S) → total seconds."""
    m = re.match(r"PT(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?", iso or "")
    if not m:
        return 0
    h, mn, s = (int(x) if x else 0 for x in m.groups())
    return h * 3600 + mn * 60 + s


def humanize(n) -> str:
    n = int(n)
    if n >= 10_000_000:
        return f"{n/10_000_000:.1f}Cr"      # crore
    if n >= 100_000:
        return f"{n/100_000:.1f}L"           # lakh
    if n >= 1_000:
        return f"{n/1_000:.1f}K"
    return str(n)


# ─────────────────────────────────────────────────────────────────────────────
# BUILD: TODAY LAYER
# ─────────────────────────────────────────────────────────────────────────────
def build_today(api_key: str, like_weight: float):
    now_ist = datetime.now(IST)
    start_of_day = now_ist.replace(hour=0, minute=0, second=0, microsecond=0)

    rows, live_counts, meta, errors = [], {}, [], []

    for channel in CHANNELS:
        ch = resolve_channel(channel, api_key)
        if ch is None or ch.get("error"):
            errors.append(f"{channel['label']}: {ch.get('error') if ch else 'unknown error'}")
            continue
        meta.append(ch)
        live_counts[ch["label"]] = 0

        vids = fetch_video_details(
            fetch_recent_uploads(ch["uploads_playlist"], api_key, 15), api_key
        )
        for v in vids:
            published = datetime.fromisoformat(
                v["snippet"]["publishedAt"].replace("Z", "+00:00")
            ).astimezone(IST)

            live = v.get("liveStreamingDetails", {})
            if v["snippet"].get("liveBroadcastContent") == "live":
                live_counts[ch["label"]] += 1
            elif live.get("actualStartTime"):
                started = datetime.fromisoformat(
                    live["actualStartTime"].replace("Z", "+00:00")
                ).astimezone(IST)
                if started >= start_of_day:
                    live_counts[ch["label"]] += 1

            if published < start_of_day:
                continue

            stats = v.get("statistics", {})
            views = int(stats.get("viewCount", 0))
            likes = int(stats.get("likeCount", 0))
            hours = max((now_ist - published).total_seconds() / 3600, 0.1)
            ratio = (views + like_weight * likes) / hours

            rows.append({
                "Channel": ch["label"],
                "Title": v["snippet"]["title"],
                "Posted (IST)": published.strftime("%I:%M %p"),
                "Views": views,
                "Likes": likes,
                "Velocity": round(ratio),
                "Breaking": "🔴" if is_breaking(v["snippet"]["title"]) else "",
                "Link": f"https://youtu.be/{v['id']}",
                "_published": published,
            })

    return pd.DataFrame(rows), live_counts, meta, errors, now_ist


# ─────────────────────────────────────────────────────────────────────────────
# BUILD: ANALYTICS LAYER  (heavier pull, cached 1h)
# ─────────────────────────────────────────────────────────────────────────────
@st.cache_data(ttl=3600, show_spinner=False)
def build_analytics(api_key: str, window: int = ANALYTICS_WINDOW):
    now_ist = datetime.now(IST)
    video_rows, channel_rows, errors = [], [], []

    for channel in CHANNELS:
        ch = resolve_channel(channel, api_key)
        if ch is None or ch.get("error"):
            errors.append(f"{channel['label']}: {ch.get('error') if ch else 'unknown error'}")
            continue

        vids = fetch_video_details(
            fetch_recent_uploads(ch["uploads_playlist"], api_key, window), api_key
        )
        if not vids:
            continue

        v_views, v_likes, v_comments, pub_dates = [], [], [], []
        shorts = 0
        for v in vids:
            stats = v.get("statistics", {})
            views = int(stats.get("viewCount", 0))
            likes = int(stats.get("likeCount", 0))
            comments = int(stats.get("commentCount", 0))
            dur = parse_duration(v.get("contentDetails", {}).get("duration", ""))
            is_short = 0 < dur <= 60
            if is_short:
                shorts += 1
            published = datetime.fromisoformat(
                v["snippet"]["publishedAt"].replace("Z", "+00:00")
            ).astimezone(IST)

            v_views.append(views)
            v_likes.append(likes)
            v_comments.append(comments)
            pub_dates.append(published)

            eng = (likes + comments) / views if views else 0
            video_rows.append({
                "Channel": ch["label"],
                "Title": v["snippet"]["title"],
                "Views": views,
                "Likes": likes,
                "Comments": comments,
                "Engagement %": round(eng * 100, 2),
                "Type": "Short" if is_short else "Long",
                "Posted": published,
                "Weekday": published.strftime("%a"),
                "Hour": published.hour,
                "Link": f"https://youtu.be/{v['id']}",
            })

        span_days = max((max(pub_dates) - min(pub_dates)).days, 1) if len(pub_dates) > 1 else 1
        total_v = sum(v_views)
        total_eng = sum(v_likes) + sum(v_comments)
        channel_rows.append({
            "Channel": ch["label"],
            "Subscribers": ch["subs"],
            "Total views (all-time)": ch["total_views"],
            "Videos analysed": len(vids),
            "Avg views / video": round(total_v / len(vids)) if vids else 0,
            "Median views": int(pd.Series(v_views).median()) if v_views else 0,
            "Avg engagement %": round((total_eng / total_v * 100), 2) if total_v else 0,
            "Uploads / week": round(len(vids) / span_days * 7, 1),
            "Shorts %": round(shorts / len(vids) * 100) if vids else 0,
            "_is_own": ch["label"] == OWN_LABEL,
        })

    return pd.DataFrame(video_rows), pd.DataFrame(channel_rows), errors, now_ist


def keyword_performance(video_df: pd.DataFrame, top_n: int = 15) -> pd.DataFrame:
    """Which title words correlate with the most views (median per word)."""
    rows = []
    for _, r in video_df.iterrows():
        words = re.findall(r"[A-Za-z\u0C00-\u0C7F]+", r["Title"].lower())
        for w in set(words):
            if len(w) < 3 or w in STOPWORDS:
                continue
            rows.append({"word": w, "views": r["Views"]})
    if not rows:
        return pd.DataFrame()
    wdf = pd.DataFrame(rows)
    agg = (
        wdf.groupby("word")
        .agg(videos=("views", "size"), median_views=("views", "median"))
        .reset_index()
    )
    agg = agg[agg["videos"] >= 3]
    if agg.empty:
        return pd.DataFrame()
    agg["median_views"] = agg["median_views"].round().astype(int)
    return agg.sort_values("median_views", ascending=False).head(top_n)


# ─────────────────────────────────────────────────────────────────────────────
# UI
# ─────────────────────────────────────────────────────────────────────────────
st.set_page_config(page_title="Real TV — Telugu News Analytics", layout="wide")
st.title("Real TV — Telugu News Competitor Analytics")

with st.sidebar:
    st.header("Settings")
    like_weight = st.slider(
        "Like weight (today's velocity)", 1, 50, 10,
        help="Velocity = (views + weight × likes) ÷ hours since posted.",
    )
    show_breaking_only = st.checkbox("Breaking news only (today tabs)", value=False)
    if st.button("Refresh all data", use_container_width=True):
        st.cache_data.clear()
        st.rerun()
    st.caption(
        "Today data caches 10 min; analytics caches 1 hour to protect your "
        "free API quota. 'Refresh all' clears both."
    )

api_key = get_api_key()

tabs = st.tabs([
    "📋 Today's feed",
    "🚀 Performance board",
    "🔴 Live per channel",
    "🏆 Leaderboard",
    "🧠 Content intelligence",
    "⭐ Real TV scorecard",
])

with st.spinner("Fetching today's videos…"):
    df, live_counts, meta, errors, now_ist = build_today(api_key, like_weight)

display_cols = ["Breaking", "Channel", "Title", "Posted (IST)", "Views", "Likes", "Velocity", "Link"]
link_cfg = {"Link": st.column_config.LinkColumn("Watch", display_text="▶ open")}

# ---- Tab 1: Today's feed ----
with tabs[0]:
    st.caption(f"Last updated: {now_ist.strftime('%d %b %Y, %I:%M %p IST')} · midnight-to-midnight IST")
    if errors:
        with st.expander(f"⚠️ {len(errors)} channel(s) couldn't be read"):
            for e in errors:
                st.write("•", e)
    if df.empty:
        st.info("No videos posted yet today. Normal early morning IST — check back later.")
    else:
        view_df = df[df["Breaking"] == "🔴"] if show_breaking_only else df
        c1, c2, c3, c4 = st.columns(4)
        c1.metric("Videos today", len(view_df))
        c2.metric("Breaking-flagged", int((df["Breaking"] == "🔴").sum()))
        c3.metric("Live now / today", sum(live_counts.values()))
        c4.metric("Channels active", df["Channel"].nunique())
        st.dataframe(
            view_df.sort_values("_published", ascending=False)[display_cols],
            use_container_width=True, hide_index=True, column_config=link_cfg,
        )

# ---- Tab 2: Performance board ----
with tabs[1]:
    st.subheader("Today's videos ranked by velocity")
    st.caption("Attention per hour — a fast-rising 2-hour video beats a slow all-day one.")
    if df.empty:
        st.info("Nothing to rank yet today.")
    else:
        view_df = df[df["Breaking"] == "🔴"] if show_breaking_only else df
        st.dataframe(
            view_df.sort_values("Velocity", ascending=False)[display_cols],
            use_container_width=True, hide_index=True, column_config=link_cfg,
        )

# ---- Tab 3: Live per channel ----
with tabs[2]:
    st.subheader("Live videos per channel (now or started today)")
    if live_counts:
        live_df = (
            pd.DataFrame([{"Channel": k, "Live today": v} for k, v in live_counts.items()])
            .sort_values("Live today", ascending=False).reset_index(drop=True)
        )
        st.dataframe(live_df, use_container_width=True, hide_index=True)
    else:
        st.info("No channel data available.")

# ── Analytics layer ──────────────────────────────────────────────────────────
with st.spinner("Crunching competitor analytics…"):
    vdf, cdf, aerrors, a_now = build_analytics(api_key)

# ---- Tab 4: Leaderboard ----
with tabs[3]:
    st.subheader("Who's winning")
    st.caption(
        f"Based on the last {ANALYTICS_WINDOW} uploads per channel. "
        "All public metrics. Click any column header to sort."
    )
    if cdf.empty:
        st.info("No analytics data available.")
    else:
        ranked = cdf.drop(columns=["_is_own"]).sort_values("Avg views / video", ascending=False)
        show = ranked.copy()
        for col in ["Subscribers", "Total views (all-time)", "Avg views / video", "Median views"]:
            show[col] = show[col].apply(humanize)
        st.dataframe(show, use_container_width=True, hide_index=True)
        st.caption("Sort by 'Uploads / week' to see who floods the feed, or "
                   "'Avg engagement %' for who has the most active audience.")

# ---- Tab 5: Content intelligence ----
with tabs[4]:
    st.subheader("What content is working")
    if vdf.empty:
        st.info("No analytics data available.")
    else:
        left, right = st.columns(2)
        with left:
            st.markdown("**🔥 Top 15 videos across all rivals**")
            top = vdf.sort_values("Views", ascending=False).head(15)[
                ["Channel", "Title", "Views", "Engagement %", "Type", "Link"]
            ].copy()
            top["Views"] = top["Views"].apply(humanize)
            st.dataframe(top, use_container_width=True, hide_index=True, column_config=link_cfg)
        with right:
            st.markdown("**🗝️ Title keywords that pull the most views**")
            kw = keyword_performance(vdf)
            if kw.empty:
                st.caption("Not enough repeated keywords yet.")
            else:
                kw_show = kw.rename(columns={
                    "word": "Keyword", "videos": "Appears in", "median_views": "Median views"
                })
                kw_show["Median views"] = kw_show["Median views"].apply(humanize)
                st.dataframe(kw_show, use_container_width=True, hide_index=True)

        st.divider()
        colA, colB = st.columns(2)
        with colA:
            st.markdown("**📐 Shorts vs long-form (median views)**")
            fmt = (
                vdf.groupby("Type")["Views"].median().round().astype(int)
                .reset_index().rename(columns={"Views": "Median views"})
            )
            st.dataframe(fmt, use_container_width=True, hide_index=True)
        with colB:
            st.markdown("**⏰ Best posting hours (median views)**")
            hourly = (
                vdf.groupby("Hour")["Views"].median().round().astype(int)
                .reset_index()
                .rename(columns={"Views": "Median views", "Hour": "Hour (IST)"})
                .sort_values("Median views", ascending=False).head(6)
            )
            st.dataframe(hourly, use_container_width=True, hide_index=True)

# ---- Tab 6: Real TV scorecard ----
with tabs[5]:
    st.subheader("Real TV vs the field")
    if cdf.empty or not cdf["_is_own"].any():
        st.info(
            "Real TV's channel wasn't found in the analytics data. "
            "Check that its row in CHANNELS resolves correctly."
        )
    else:
        own = cdf[cdf["_is_own"]].iloc[0]
        field = cdf[~cdf["_is_own"]]

        def rank_of(col):
            rank = int((cdf[col] > own[col]).sum()) + 1
            return rank, len(cdf)

        metrics = [
            ("Subscribers", "Subscribers", True),
            ("Avg views / video", "Avg views / video", True),
            ("Avg engagement %", "Avg engagement %", False),
            ("Uploads / week", "Uploads / week", False),
        ]
        cols = st.columns(len(metrics))
        for (label, col, is_count), c in zip(metrics, cols):
            rank, total = rank_of(col)
            val = own[col]
            disp = humanize(val) if is_count else val
            median = field[col].median()
            med_disp = humanize(median) if is_count else round(median, 2)
            c.metric(f"{label} (#{rank}/{total})", disp, f"median {med_disp}", delta_color="off")

        st.divider()
        st.markdown("**Where Real TV stands, in plain terms:**")
        insights = []

        av_rank, total = rank_of("Avg views / video")
        insights.append(
            f"• Average views per video ranks **#{av_rank} of {total}**. "
            + ("Strong reach relative to the field."
               if av_rank <= total / 2 else
               "Reach per video trails most rivals — the biggest lever to pull.")
        )

        up_own = own["Uploads / week"]
        up_med = field["Uploads / week"].median()
        if up_own < up_med * 0.8:
            insights.append(
                f"• Posts **{up_own}/week** vs field median **{up_med}/week** — "
                "output is low. More at-bats usually means more chances to catch a trend."
            )
        elif up_own > up_med * 1.2:
            insights.append(
                f"• Posts **{up_own}/week** vs median **{up_med}** — high output. "
                "Make sure volume isn't diluting per-video quality."
            )
        else:
            insights.append(f"• Upload cadence (**{up_own}/week**) is about typical for the field.")

        eng_own = own["Avg engagement %"]
        eng_med = field["Avg engagement %"].median()
        insights.append(
            f"• Engagement rate **{eng_own}%** vs median **{round(eng_med,2)}%** — "
            + ("audience is more active than most rivals'. A real strength."
               if eng_own >= eng_med else
               "viewers engage less than rivals'; stronger hooks and CTAs could help.")
        )

        insights.append(
            f"• **{own['Shorts %']}%** of recent uploads are Shorts. "
            "Check Content intelligence to see whether Shorts or long-form win in this niche."
        )

        for line in insights:
            st.markdown(line)

        st.divider()
        st.markdown("**Real TV — recent videos (top by views)**")
        own_vids = vdf[vdf["Channel"] == OWN_LABEL].sort_values("Views", ascending=False)
        if own_vids.empty:
            st.caption("No recent Real TV videos in the window.")
        else:
            show = own_vids.head(15)[
                ["Title", "Views", "Likes", "Comments", "Engagement %", "Type", "Link"]
            ].copy()
            show["Views"] = show["Views"].apply(humanize)
            st.dataframe(show, use_container_width=True, hide_index=True, column_config=link_cfg)

    st.caption(
        f"Analytics window: last {ANALYTICS_WINDOW} uploads per channel · "
        f"updated {a_now.strftime('%d %b %Y, %I:%M %p IST')}. "
        "Private metrics (watch-time, retention, audience) available for Real TV "
        "later via the YouTube Analytics API."
    )
