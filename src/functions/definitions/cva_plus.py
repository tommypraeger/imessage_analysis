from typing import Dict, Optional, Tuple

import pandas as pd

from src.functions import Function
from src.functions.definitions.message_series import add_message_series_columns
from src.utils import constants, helpers
from src.utils.conversation_score import score_conversations

CVA_PLUS_CATEGORY = "CVA+ Rating"
VOLUME_COMPONENT_CATEGORY = "Volume component"
EFFICIENCY_COMPONENT_CATEGORY = "Efficiency component"
# the raw inputs, before normalizing and weighting (efficiency ones before the
# audience adjustment, which is its own column)
RAW_INPUT_CATEGORIES = {
    "message_series": "Message series",
    "reactions_sent": "Reactions sent",
    "conversations_participated": "Conversations joined",
    "join_rate_raw": "Join rate (%)",
    "conversations_started": "Conversations started",
    "conversation_value": "Conversation value",
    "best_reactions_raw": "Best reactions per series",
    "hit_rate_raw": "Series hit rate (%)",
    "audience_factor": "Audience factor",
}

CVA_DEFAULT_VOLUME_WEIGHT = 50.0
CVA_DEFAULT_EFFICIENCY_WEIGHT = 50.0
CVA_REACTION_EFFICIENCY_WEIGHTS = {
    "love": 1.2,
    "like": 0.5,
    "dislike": 0.0,
    "laugh": 1.2,
    "emphasize": 1.0,
    "question": 0.0,
    "custom emoji": 1.2,
}

# Volume: how much you put in. Message series (a run of texts from one person)
# instead of raw messages, so burst-texters and one-line texters count alike.
VOLUME_METRIC_KEYS = [
    "message_series",
    "reactions_sent",
    "conversations_participated",
    "conversations_started",
    "conversation_value",
]
# Efficiency: how well it lands, per series, adjusted for how generous each
# person's audience is (you can't react to yourself, so heavy reactors face a
# stingier crowd).
EFFICIENCY_METRIC_KEYS = [
    "best_reactions_per_series",
    "series_hit_rate",
]
CVA_METRIC_WEIGHTS = {
    "message_series": 1.0,
    # reacting is participation only volume sees; reactions received are left
    # to efficiency, which scores them per series and audience-adjusted
    "reactions_sent": 0.4,
    "conversations_participated": 0.75,
    # who sends the first message after a lull is noisy; conversation_value
    # credits whoever actually carried each conversation instead
    "conversations_started": 0.5,
    "conversation_value": 1.25,
    # weighted reactions on the best-received message of each series
    "best_reactions_per_series": 1.5,
    # share of series where any message got a reaction (other than ? or 👎)
    "series_hit_rate": 1.0,
}


class CVAPlus(Function):
    def __init__(self):
        self._original_messages_df: Optional[pd.DataFrame] = None
        self._conversation_value: Optional[pd.DataFrame] = None
        self._member_stats_cache: Dict[str, Dict[str, Dict[str, float]]] = {}
        self._score_cache: Dict[
            Tuple[str, float, float], Dict[str, Dict[str, float]]
        ] = {}

    @staticmethod
    def get_function_name():
        return "cva_plus"

    @staticmethod
    def get_categories():
        return [
            CVA_PLUS_CATEGORY,
            VOLUME_COMPONENT_CATEGORY,
            EFFICIENCY_COMPONENT_CATEGORY,
            *RAW_INPUT_CATEGORIES.values(),
        ]

    @staticmethod
    def get_categories_allowing_graph_total():
        return []

    def process_messages_df(self, df, args):
        minutes_threshold = getattr(args, "minutes_threshold", None)
        df = helpers.compute_conversation_columns(
            df, minutes_threshold=minutes_threshold
        )
        df = add_message_series_columns(df, minutes_threshold=minutes_threshold)
        self._original_messages_df = helpers.add_reactions_for_each_message(df)
        self._conversation_value = self._score_conversations(df, minutes_threshold)
        self._member_stats_cache.clear()
        self._score_cache.clear()
        return df

    @staticmethod
    def _score_conversations(df, minutes_threshold) -> pd.DataFrame:
        """One row per (conversation, member involved): share, value, starter
        flag and period. Uses the same split as the report's conversation
        slides (a late inline reply counts toward the conversation it answers),
        so joined / started / value all agree with them."""
        members = sorted(str(m) for m in df["sender"].dropna().unique())
        convs, shares = score_conversations(df, members, minutes=minutes_threshold)
        value = shares.reset_index()
        value.columns = ["conversation", "sender", "share"]
        value["value"] = value["share"] * value["conversation"].map(convs["score"])
        value["started"] = value["sender"] == value["conversation"].map(
            convs["starter"]
        )
        if "time_period" in df.columns:
            # a conversation belongs to the period it started in
            period_at = df.drop_duplicates("time").set_index("time")["time_period"]
            starts = convs["start"].map(period_at)
            value["time_period"] = value["conversation"].map(starts)
        return value

    def _get_weight_split(self, args) -> Tuple[float, float]:
        volume_weight = getattr(args, "cva_volume_weight", None)
        efficiency_weight = getattr(args, "cva_efficiency_weight", None)
        if volume_weight is None and efficiency_weight is None:
            volume_weight = CVA_DEFAULT_VOLUME_WEIGHT
            efficiency_weight = CVA_DEFAULT_EFFICIENCY_WEIGHT
        elif volume_weight is None:
            efficiency_weight = max(0.0, min(100.0, float(efficiency_weight or 0.0)))
            volume_weight = 100.0 - efficiency_weight
        elif efficiency_weight is None:
            volume_weight = max(0.0, min(100.0, float(volume_weight or 0.0)))
            efficiency_weight = 100.0 - volume_weight
        else:
            volume_weight = max(0.0, float(volume_weight))
            efficiency_weight = max(0.0, float(efficiency_weight))
            total = volume_weight + efficiency_weight
            if total == 0:
                volume_weight = efficiency_weight = 50.0
            else:
                volume_weight = (volume_weight / total) * 100.0
                efficiency_weight = (efficiency_weight / total) * 100.0
        return volume_weight, efficiency_weight

    def _build_member_stats(self, df, time_period: Optional[str]):
        cache_key = time_period if time_period is not None else "__all__"
        if cache_key in self._member_stats_cache:
            return self._member_stats_cache[cache_key]

        messages = helpers.get_messages(df, time_period=time_period)
        messages = messages[messages["sender"].notna()].copy()

        if self._original_messages_df is None:
            originals = helpers.add_reactions_for_each_message(df)
        else:
            originals = self._original_messages_df

        if time_period is not None and "time_period" in originals.columns:
            originals = originals[originals["time_period"] == time_period]
        originals = originals[originals["sender"].notna()].copy()

        if "message_type" in messages.columns:
            message_types = messages["message_type"].astype("string")
            reaction_rows = messages[message_types.isin(constants.REACTION_TYPES)]
            reactions_sent_counts = reaction_rows.groupby("sender").size().to_dict()
        else:
            reactions_sent_counts = {}

        sender_series = messages["sender"].astype("string")
        member_names = sorted([str(name) for name in sender_series.unique().tolist()])

        series = self._series_stats(originals)
        audience = self._audience_factors(originals, series)
        conv_value = getattr(self, "_conversation_value", None)
        if conv_value is None:
            conv_value = self._score_conversations(df, None)
        if time_period is not None and "time_period" in conv_value:
            conv_value = conv_value[conv_value["time_period"] == time_period]
        by_member = conv_value.groupby("sender")
        value_by_member = by_member["value"].sum().to_dict()
        joined_by_member = by_member.size().to_dict()
        started_by_member = by_member["started"].sum().to_dict()
        total_conversations = conv_value["conversation"].nunique()
        stats = {}
        for member in member_names:
            n_series, best_total, hits = series.get(member, (0, 0.0, 0))
            fair = audience.get(member, 1.0)
            best_raw = helpers.safe_divide(best_total, n_series)
            hit_raw = helpers.safe_divide(hits, n_series)
            stats[member] = {
                "message_series": float(n_series),
                "reactions_sent": float(reactions_sent_counts.get(member, 0)),
                "conversations_participated": float(joined_by_member.get(member, 0)),
                "join_rate_raw": 100
                * helpers.safe_divide(
                    joined_by_member.get(member, 0), total_conversations
                ),
                "conversations_started": float(started_by_member.get(member, 0)),
                "conversation_value": float(value_by_member.get(member, 0.0)),
                "best_reactions_per_series": best_raw * fair,
                "series_hit_rate": hit_raw * fair,
                "best_reactions_raw": best_raw,
                "hit_rate_raw": hit_raw * 100,
                "audience_factor": fair,
            }

        self._member_stats_cache[cache_key] = stats
        return stats

    @staticmethod
    def _series_stats(originals: pd.DataFrame) -> Dict[str, Tuple[int, float, int]]:
        """member -> (series, sum of each series' best weighted reactions,
        series where a message got a positively weighted reaction). Series are runs of one person's messages,
        reactions ignored, restarting after a conversation gap."""
        if not len(originals):
            return {}
        o = originals.sort_values("time", kind="stable")
        new = o["sender"].ne(o["sender"].shift())
        for col in ("is new message series?", "is conversation starter?"):
            if col in o.columns:
                new = new | o[col].fillna(False).astype(bool)
        series_id = new.cumsum()
        weights = CVA_REACTION_EFFICIENCY_WEIGHTS
        weighted = o["reactions_per_user"].map(
            lambda reactions: (
                sum(weights.get(str(kind), 1.0) for _, kind in (reactions or []))
                if isinstance(reactions, list)
                else 0.0
            )
        )
        per_series = pd.DataFrame(
            {
                "sender": o["sender"],
                "best": weighted,
                # a hit is a reaction that counts for something (not ? or 👎)
                "hit": weighted > 0,
            }
        ).groupby(series_id)
        per_series = pd.DataFrame(
            {
                "sender": per_series["sender"].first(),
                "best": per_series["best"].max(),
                "hit": per_series["hit"].any(),
            }
        )
        grouped = per_series.groupby("sender")
        return {
            str(member): (int(len(g)), float(g["best"].sum()), int(g["hit"].sum()))
            for member, g in grouped
        }

    @staticmethod
    def _audience_factors(
        originals: pd.DataFrame, series: Dict[str, Tuple[int, float, int]]
    ) -> Dict[str, float]:
        """member -> how much to scale their efficiency for who can react to them.

        Nobody reacts to their own messages, so a heavy reactor's audience is
        missing its most generous member while everyone else's includes them.
        Each person's expected reactions per series is the sum of everyone
        else's reaction rate (weighted reactions they gave ÷ series sent by
        others); the factor is the group's average expectation over theirs, so
        a stingier audience counts up and a more generous one counts down.
        """
        if not len(originals) or not series:
            return {}
        weights = CVA_REACTION_EFFICIENCY_WEIGHTS
        given: Dict[str, float] = {}
        for sender, reactions in zip(
            originals["sender"], originals["reactions_per_user"]
        ):
            if not isinstance(reactions, list):
                continue
            for giver, kind in reactions:
                if giver != sender:
                    given[giver] = given.get(giver, 0.0) + weights.get(str(kind), 1.0)
        members = list(series)
        total_series = sum(n for n, _, _ in series.values())
        rate = {
            g: helpers.safe_divide(
                given.get(g, 0.0), total_series - series.get(g, (0, 0, 0))[0]
            )
            for g in members
        }
        expected = {m: sum(r for g, r in rate.items() if g != m) for m in members}
        average = sum(expected.values()) / len(expected)
        if average <= 0:
            return {}
        return {m: (average / e if e > 0 else 1.0) for m, e in expected.items()}

    def _normalize_metric(self, values: Dict[str, float]) -> Dict[str, float]:
        if not values:
            return {}
        avg_value = sum(values.values()) / len(values)
        if avg_value <= 0:
            return {member: 0.0 for member in values}
        return {
            member: helpers.safe_divide(value, avg_value) * 100.0
            for member, value in values.items()
        }

    def _average_metric_scores(self, metrics_with_keys):
        if not metrics_with_keys:
            return {}
        members = set()
        for _, metric_scores in metrics_with_keys:
            members.update(metric_scores.keys())
        if not members:
            return {}
        members = sorted(members)
        totals = {member: 0.0 for member in members}
        weight_sum = 0.0
        for metric_key, metric_scores in metrics_with_keys:
            weight = CVA_METRIC_WEIGHTS.get(metric_key, 1.0)
            if weight <= 0:
                continue
            weight_sum += weight
            for member in members:
                totals[member] += metric_scores.get(member, 0.0) * weight
        if weight_sum <= 0:
            weight_sum = len(metrics_with_keys)
        for member in totals:
            totals[member] = helpers.safe_divide(totals[member], weight_sum)
        return totals

    def _compute_scores(self, df, args, time_period: Optional[str]):
        volume_weight, efficiency_weight = self._get_weight_split(args)
        cache_key = (
            time_period if time_period is not None else "__all__",
            round(volume_weight, 4),
            round(efficiency_weight, 4),
        )
        if cache_key in self._score_cache:
            return self._score_cache[cache_key]

        member_stats = self._build_member_stats(df, time_period)
        if not member_stats:
            scores = {}
            self._score_cache[cache_key] = scores
            return scores

        volume_metric_dicts = []
        for metric_key in VOLUME_METRIC_KEYS:
            values = {
                member: stats[metric_key] for member, stats in member_stats.items()
            }
            volume_metric_dicts.append((metric_key, self._normalize_metric(values)))

        efficiency_metric_dicts = []
        for metric_key in EFFICIENCY_METRIC_KEYS:
            values = {
                member: stats[metric_key] for member, stats in member_stats.items()
            }
            efficiency_metric_dicts.append((metric_key, self._normalize_metric(values)))

        volume_component = self._average_metric_scores(volume_metric_dicts)
        efficiency_component = self._average_metric_scores(efficiency_metric_dicts)

        total_weight = volume_weight + efficiency_weight
        if total_weight <= 0:
            total_weight = 100.0
            volume_weight = efficiency_weight = 50.0
        volume_fraction = volume_weight / total_weight
        efficiency_fraction = efficiency_weight / total_weight

        raw_scores = {}
        for member in member_stats:
            raw_scores[member] = (
                volume_component.get(member, 0.0) * volume_fraction
                + efficiency_component.get(member, 0.0) * efficiency_fraction
            )

        avg_raw = sum(raw_scores.values()) / len(raw_scores)
        normalized_scores = {}
        if avg_raw > 0:
            for member, value in raw_scores.items():
                normalized_scores[member] = helpers.safe_divide(value, avg_raw) * 100.0
        else:
            normalized_scores = {member: 0.0 for member in raw_scores}

        result = {}
        for member in member_stats:
            result[member] = {
                "rating": round(normalized_scores.get(member, 0.0), 2),
                "volume": round(volume_component.get(member, 0.0), 2),
                "efficiency": round(efficiency_component.get(member, 0.0), 2),
            }

        self._score_cache[cache_key] = result
        return result

    def get_results(self, output_dict, df, args, member_name=None, time_period=None):
        scores = self._compute_scores(df, args, time_period)
        target = member_name
        member_scores = scores.get(
            target, {"rating": 0.0, "volume": 0.0, "efficiency": 0.0}
        )
        output_dict[CVA_PLUS_CATEGORY].append(member_scores["rating"])
        output_dict[VOLUME_COMPONENT_CATEGORY].append(member_scores["volume"])
        output_dict[EFFICIENCY_COMPONENT_CATEGORY].append(member_scores["efficiency"])
        stats = self._build_member_stats(df, time_period).get(target, {})
        for key, category in RAW_INPUT_CATEGORIES.items():
            value = stats.get(key, 0.0)
            counts = VOLUME_METRIC_KEYS[:4]  # series, reactions, conversations
            output_dict[category].append(
                int(round(value)) if key in counts else round(value, 2)
            )
