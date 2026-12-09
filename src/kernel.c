#include "tt_internal.h"
#include "json.h"

#include <errno.h>
#include <stdarg.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>

typedef struct {
    char *lane_id;
    char *language;
    char **fragment_ids;
    size_t fragment_count;
    size_t fragment_capacity;
    size_t *member_indices;
    size_t member_count;
    size_t member_capacity;
} LaneResult;

typedef struct {
    char *group_id;
    char *turn_id;
    size_t rank;
    int64_t first_stream_seq;
    int64_t start_ms;
    int64_t end_ms;
    char **fragment_ids;
    size_t fragment_count;
    size_t fragment_capacity;
    size_t *member_indices;
    size_t member_count;
    size_t member_capacity;
    LaneResult *lanes;
    size_t lane_count;
    size_t lane_capacity;
} GroupResult;

typedef struct {
    char *event_id;
    char *fragment_id;
    char *source_batch_id;
    size_t source_pos;
    int64_t source_stream_seq;
    int64_t source_seq;
    char *turn_id;
    char *group_id;
    size_t group_rank;
    size_t group_order;
    char *language;
    char *lane_id;
    size_t lane_rank;
    char *channel;
    TtBoundaryRole boundary_role;
    int64_t piece_index;
    int64_t piece_count;
    int64_t original_start_ms;
    int64_t original_end_ms;
    int64_t start_ms;
    int64_t end_ms;
    char *text;
    char **revision_ids;
    size_t revision_count;
    size_t revision_capacity;
    char **cancel_ids;
    size_t cancel_count;
    size_t cancel_capacity;
    char **cancel_reasons;
    size_t cancel_reason_count;
    size_t cancel_reason_capacity;
    int canceled;
    int review_required;
    char **review_reasons;
    size_t reason_count;
    size_t reason_capacity;
    char *decision;
} FragmentResult;

typedef struct {
    size_t pos;
    int64_t stream_seq;
    char *batch_id;
    char *event_id;
    const char *op_name;
    char *turn_id;
    char *language;
    char *group_id;
    char *lane_id;
    char *fragment_id;
    char *target_event_id;
    char *target_fragment_id;
    char *resolved_event_id;
    char *resolved_fragment_id;
    int has_placement;
    size_t group_rank;
    size_t group_order;
    size_t lane_rank;
    char **revision_ids;
    size_t revision_count;
    size_t revision_capacity;
    char **cancel_ids;
    size_t cancel_count;
    size_t cancel_capacity;
    char *decision;
} AuditEvent;

struct TtResult {
    TtMode mode;
    uint64_t naive_checksum;
    char *batch_id;
    int64_t batch_seq;
    size_t input_events;
    GroupResult *groups;
    size_t group_count;
    size_t group_capacity;
    FragmentResult *fragments;
    size_t fragment_count;
    size_t fragment_capacity;
    AuditEvent *audit_events;
    size_t audit_count;
    size_t audit_capacity;
};

typedef struct {
    size_t event_index;
    int64_t sequence;
    size_t pos;
    const char *identifier;
} OperationRef;

static void build_error(char **error, const char *format, ...) {
    if (!error) return;
    va_list arguments;
    va_start(arguments, format);
    va_list copy;
    va_copy(copy, arguments);
    int needed = vsnprintf(NULL, 0, format, copy);
    va_end(copy);
    if (needed >= 0) {
        char *message = malloc((size_t)needed + 1);
        if (message) {
            vsnprintf(message, (size_t)needed + 1, format, arguments);
            *error = message;
        }
    }
    va_end(arguments);
}

static int append_string(char ***array, size_t *count, size_t *capacity, const char *value) {
    if (*count == *capacity) {
        size_t new_capacity = *capacity ? *capacity * 2 : 8;
        char **new_array = realloc(*array, new_capacity * sizeof(*new_array));
        if (!new_array) return -1;
        *array = new_array;
        *capacity = new_capacity;
    }
    (*array)[*count] = strdup(value ? value : "");
    if (!(*array)[*count]) return -1;
    ++*count;
    return 0;
}

static int append_size(size_t **array, size_t *count, size_t *capacity, size_t value) {
    if (*count == *capacity) {
        size_t new_capacity = *capacity ? *capacity * 2 : 16;
        size_t *new_array = realloc(*array, new_capacity * sizeof(*new_array));
        if (!new_array) return -1;
        *array = new_array;
        *capacity = new_capacity;
    }
    (*array)[(*count)++] = value;
    return 0;
}

static void free_string_array(char **array, size_t count) {
    for (size_t index = 0; index < count; ++index) free(array[index]);
    free(array);
}

static const char *op_name(TtOp op) {
    switch (op) {
        case TT_OP_REVISION: return "revision";
        case TT_OP_CANCEL: return "cancel";
        case TT_OP_UPSERT:
        default: return "upsert";
    }
}

static const char *boundary_name(TtBoundaryRole role) {
    switch (role) {
        case TT_BOUNDARY_HEAD: return "head";
        case TT_BOUNDARY_MIDDLE: return "middle";
        case TT_BOUNDARY_TAIL: return "tail";
        case TT_BOUNDARY_WHOLE: return "whole";
        case TT_BOUNDARY_NONE:
        default: return "none";
    }
}

static int compare_fragments(const FragmentResult *left, const FragmentResult *right) {
    if (left->start_ms != right->start_ms)
        return left->start_ms < right->start_ms ? -1 : 1;
    if (left->end_ms != right->end_ms)
        return left->end_ms < right->end_ms ? -1 : 1;
    if (left->source_stream_seq != right->source_stream_seq)
        return left->source_stream_seq < right->source_stream_seq ? -1 : 1;
    if (left->source_pos != right->source_pos)
        return left->source_pos < right->source_pos ? -1 : 1;
    return strcmp(left->event_id ? left->event_id : "",
                  right->event_id ? right->event_id : "");
}

static int compare_fragment_indices(const void *left, const void *right, void *context) {
    const size_t left_index = *(const size_t *)left;
    const size_t right_index = *(const size_t *)right;
    const FragmentResult *fragments = (const FragmentResult *)context;
    return compare_fragments(&fragments[left_index], &fragments[right_index]);
}

static int compare_groups(const void *left, const void *right) {
    const GroupResult *left_group = left;
    const GroupResult *right_group = right;
    if (left_group->first_stream_seq != right_group->first_stream_seq)
        return left_group->first_stream_seq < right_group->first_stream_seq ? -1 : 1;
    return strcmp(left_group->turn_id ? left_group->turn_id : "",
                  right_group->turn_id ? right_group->turn_id : "");
}

static int compare_operation_refs(const void *left, const void *right) {
    const OperationRef *left_ref = left;
    const OperationRef *right_ref = right;
    if (left_ref->sequence != right_ref->sequence)
        return left_ref->sequence < right_ref->sequence ? -1 : 1;
    if (left_ref->pos != right_ref->pos)
        return left_ref->pos < right_ref->pos ? -1 : 1;
    return strcmp(left_ref->identifier ? left_ref->identifier : "",
                  right_ref->identifier ? right_ref->identifier : "");
}

static int compare_event_indices_for_naive(const void *left, const void *right, void *context) {
    const TtEventArray *events = (const TtEventArray *)context;
    size_t left_index = *(const size_t *)left;
    size_t right_index = *(const size_t *)right;
    const TtEvent *left_event = &events->events[left_index];
    const TtEvent *right_event = &events->events[right_index];
    if (left_event->start_ms != right_event->start_ms)
        return left_event->start_ms < right_event->start_ms ? -1 : 1;
    if (left_event->end_ms != right_event->end_ms)
        return left_event->end_ms < right_event->end_ms ? -1 : 1;
    if (left_event->stream_seq != right_event->stream_seq)
        return left_event->stream_seq < right_event->stream_seq ? -1 : 1;
    if (left_event->pos != right_event->pos)
        return left_event->pos < right_event->pos ? -1 : 1;
    return strcmp(left_event->event_id ? left_event->event_id : "",
                  right_event->event_id ? right_event->event_id : "");
}

static int resolve_operation_target(const TtEvent *operation,
                                    const TtStringMap *event_map,
                                    const TtStringMap *fragment_map,
                                    const size_t *event_to_fragment,
                                    size_t *fragment_index,
                                    char **error) {
    if (operation->target_event_id && *operation->target_event_id) {
        size_t event_index = 0;
        if (!tt_string_map_get(event_map, operation->target_event_id, &event_index)) {
            build_error(error, "operation %s targets missing event_id %s",
                        operation->event_id ? operation->event_id : "?",
                        operation->target_event_id);
            return -1;
        }
        if (event_to_fragment[event_index] == SIZE_MAX) {
            build_error(error, "operation %s target %s is not an upsert fragment",
                        operation->event_id ? operation->event_id : "?",
                        operation->target_event_id);
            return -1;
        }
        *fragment_index = event_to_fragment[event_index];
        return 0;
    }
    if (operation->target_fragment_id && *operation->target_fragment_id) {
        if (!tt_string_map_get(fragment_map, operation->target_fragment_id, fragment_index)) {
            build_error(error, "operation %s targets missing fragment_id %s",
                        operation->event_id ? operation->event_id : "?",
                        operation->target_fragment_id);
            return -1;
        }
        return 0;
    }
    build_error(error, "operation %s has no target_event_id or target_fragment_id",
                operation->event_id ? operation->event_id : "?");
    return -1;
}

/* The explicit naive baseline: for every source event, rebuild turn groups by
 * linear lookup and re-sort every group. It is intentionally O(n^2 log n). */
static uint64_t run_naive_regroup_baseline(const TtEventArray *events) {
    size_t *segment_indices = malloc(events->count * sizeof(*segment_indices));
    if (!segment_indices) return 0;
    size_t segment_count = 0;
    for (size_t index = 0; index < events->count; ++index) {
        if (events->events[index].op == TT_OP_UPSERT)
            segment_indices[segment_count++] = index;
    }

    uint64_t checksum = 0x9e3779b97f4a7c15ULL;
    for (size_t pivot = 0; pivot < segment_count; ++pivot) {
        char **turn_keys = NULL;
        size_t *member_counts = NULL;
        size_t *member_capacities = NULL;
        size_t **members = NULL;
        size_t turn_count = 0;

        for (size_t segment_position = 0; segment_position < segment_count; ++segment_position) {
            const TtEvent *event = &events->events[segment_indices[segment_position]];
            size_t turn_index = 0;
            while (turn_index < turn_count &&
                   strcmp(turn_keys[turn_index], event->turn_id ? event->turn_id : "") != 0) {
                ++turn_index;
            }
            if (turn_index == turn_count) {
                char **new_keys = realloc(turn_keys, (turn_count + 1) * sizeof(*new_keys));
                size_t *new_counts = realloc(member_counts, (turn_count + 1) * sizeof(*new_counts));
                size_t *new_caps = realloc(member_capacities, (turn_count + 1) * sizeof(*new_caps));
                size_t **new_members = realloc(members, (turn_count + 1) * sizeof(*new_members));
                if (!new_keys || !new_counts || !new_caps || !new_members) {
                    free(new_keys); free(new_counts); free(new_caps); free(new_members);
                    for (size_t index = 0; index < turn_count; ++index) {
                        free(turn_keys[index]);
                        free(members[index]);
                    }
                    free(turn_keys); free(member_counts); free(member_capacities); free(members);
                    free(segment_indices);
                    return checksum;
                }
                turn_keys = new_keys; member_counts = new_counts;
                member_capacities = new_caps; members = new_members;
                turn_keys[turn_count] = strdup(event->turn_id ? event->turn_id : "");
                member_counts[turn_count] = 0;
                member_capacities[turn_count] = 0;
                members[turn_count] = NULL;
                ++turn_count;
            }
            if (member_counts[turn_index] == member_capacities[turn_index]) {
                size_t new_capacity = member_capacities[turn_index] ?
                                      member_capacities[turn_index] * 2 : 16;
                size_t *new_members = realloc(members[turn_index],
                                               new_capacity * sizeof(*new_members));
                if (!new_members) break;
                members[turn_index] = new_members;
                member_capacities[turn_index] = new_capacity;
            }
            members[turn_index][member_counts[turn_index]++] = segment_indices[segment_position];
        }

        for (size_t turn_index = 0; turn_index < turn_count; ++turn_index) {
            qsort_r(members[turn_index], member_counts[turn_index], sizeof(size_t),
                    compare_event_indices_for_naive, (void *)events);
            for (size_t position = 0; position < member_counts[turn_index]; ++position) {
                const TtEvent *event = &events->events[members[turn_index][position]];
                checksum ^= (uint64_t)(event->start_ms + 1) *
                            (uint64_t)(position + 1) + (uint64_t)event->stream_seq;
                checksum = (checksum << 1) | (checksum >> 63);
            }
        }

        for (size_t index = 0; index < turn_count; ++index) {
            free(turn_keys[index]);
            free(members[index]);
        }
        free(turn_keys);
        free(member_counts);
        free(member_capacities);
        free(members);
    }
    free(segment_indices);
    return checksum;
}

TtResult *tt_build_result(TtEventArray *events, TtMode mode, char **error) {
    TtResult *result = calloc(1, sizeof(*result));
    if (!result) {
        build_error(error, "out of memory for result");
        return NULL;
    }
    result->mode = mode;
    result->input_events = events->count;
    if (events->count > 0) {
        result->batch_id = strdup(events->events[0].batch_id ? events->events[0].batch_id : "");
        result->batch_seq = events->events[0].batch_seq;
    } else {
        result->batch_id = strdup("");
    }
    if (!result->batch_id) goto memory_error;

    if (mode == TT_MODE_NAIVE)
        result->naive_checksum = run_naive_regroup_baseline(events);

    size_t *event_to_fragment = NULL;
    size_t *operation_target = NULL;
    event_to_fragment = malloc(events->count * sizeof(*event_to_fragment));
    operation_target = malloc(events->count * sizeof(*operation_target));
    if (!event_to_fragment || !operation_target) goto memory_error;
    for (size_t index = 0; index < events->count; ++index) {
        event_to_fragment[index] = SIZE_MAX;
        operation_target[index] = SIZE_MAX;
    }

    TtStringMap event_map = {0};
    TtStringMap fragment_map = {0};
    TtStringMap turn_map = {0};
    if (tt_string_map_init(&event_map, events->count) != 0 ||
        tt_string_map_init(&fragment_map, events->count) != 0 ||
        tt_string_map_init(&turn_map, events->count) != 0) {
        tt_string_map_free(&event_map);
        tt_string_map_free(&fragment_map);
        tt_string_map_free(&turn_map);
        free(event_to_fragment);
        free(operation_target);
        goto memory_error;
    }

    for (size_t event_index = 0; event_index < events->count; ++event_index) {
        TtEvent *event = &events->events[event_index];
        if (event->event_id)
            tt_string_map_put(&event_map, event->event_id, event_index);

        if (event->op != TT_OP_UPSERT) continue;
        if (!event->turn_id || !*event->turn_id || !event->language || !*event->language) {
            build_error(error, "upsert event %s requires turn_id and language",
                        event->event_id ? event->event_id : "?");
            goto build_failed;
        }

        FragmentResult fragment;
        memset(&fragment, 0, sizeof(fragment));
        fragment.event_id = strdup(event->event_id ? event->event_id : "");
        fragment.fragment_id = strdup(event->fragment_id && *event->fragment_id ?
                                       event->fragment_id : event->event_id);
        fragment.source_batch_id = strdup(event->batch_id ? event->batch_id : "");
        fragment.source_pos = event->pos;
        fragment.source_stream_seq = event->stream_seq;
        fragment.source_seq = event->seq;
        fragment.turn_id = tt_trim_copy(event->turn_id);
        fragment.language = tt_normalize_language(event->language);
        fragment.channel = strdup(event->channel ? event->channel : "");
        fragment.boundary_role = event->boundary_role;
        fragment.piece_index = event->piece_index;
        fragment.piece_count = event->piece_count;
        fragment.original_start_ms = event->start_ms;
        fragment.original_end_ms = event->end_ms;
        fragment.start_ms = event->start_ms;
        fragment.end_ms = event->end_ms;
        fragment.text = strdup(event->text ? event->text : "");
        if (!fragment.event_id || !fragment.fragment_id || !fragment.source_batch_id ||
            !fragment.turn_id || !fragment.language || !fragment.channel || !fragment.text)
            goto fragment_memory_error;

        if (result->fragment_count == result->fragment_capacity) {
            size_t new_capacity = result->fragment_capacity ? result->fragment_capacity * 2 : 64;
            FragmentResult *new_fragments = realloc(result->fragments,
                                                     new_capacity * sizeof(*new_fragments));
            if (!new_fragments) goto fragment_memory_error;
            result->fragments = new_fragments;
            result->fragment_capacity = new_capacity;
        }
        result->fragments[result->fragment_count++] = fragment;
        size_t fragment_index = result->fragment_count - 1;
        event_to_fragment[event_index] = fragment_index;
        if (event->fragment_id && *event->fragment_id)
            tt_string_map_put(&fragment_map, event->fragment_id, fragment_index);
    }

    OperationRef *revision_refs = calloc(events->count, sizeof(*revision_refs));
    OperationRef *cancel_refs = calloc(events->count, sizeof(*cancel_refs));
    if (!revision_refs || !cancel_refs) {
        free(revision_refs);
        free(cancel_refs);
        goto memory_error;
    }
    size_t revision_count = 0;
    size_t cancel_count = 0;
    for (size_t event_index = 0; event_index < events->count; ++event_index) {
        TtEvent *event = &events->events[event_index];
        if (event->op == TT_OP_REVISION) {
            revision_refs[revision_count++] = (OperationRef){
                .event_index = event_index,
                .sequence = event->revision_seq,
                .pos = event->pos,
                .identifier = event->revision_id ? event->revision_id : event->event_id
            };
        } else if (event->op == TT_OP_CANCEL) {
            cancel_refs[cancel_count++] = (OperationRef){
                .event_index = event_index,
                .sequence = 0,
                .pos = event->pos,
                .identifier = event->cancel_id ? event->cancel_id : event->event_id
            };
        }
    }
    qsort(revision_refs, revision_count, sizeof(*revision_refs), compare_operation_refs);
    qsort(cancel_refs, cancel_count, sizeof(*cancel_refs), compare_operation_refs);

    for (size_t index = 0; index < revision_count; ++index) {
        TtEvent *operation = &events->events[revision_refs[index].event_index];
        size_t fragment_index = 0;
        if (resolve_operation_target(operation, &event_map, &fragment_map,
                                     event_to_fragment, &fragment_index, error) != 0)
            goto build_failed;
        operation_target[operation - events->events] = fragment_index;
        FragmentResult *fragment = &result->fragments[fragment_index];
        if (append_string(&fragment->revision_ids, &fragment->revision_count,
                          &fragment->revision_capacity,
                          operation->revision_id && *operation->revision_id ?
                          operation->revision_id : operation->event_id) != 0)
            goto memory_error;
        if (operation->has_revision_text) {
            free(fragment->text);
            fragment->text = strdup(operation->revision_text ? operation->revision_text : "");
            if (!fragment->text) goto memory_error;
        }
        if (operation->has_revision_start) fragment->start_ms = operation->revision_start_ms;
        if (operation->has_revision_end) fragment->end_ms = operation->revision_end_ms;
    }

    for (size_t index = 0; index < cancel_count; ++index) {
        TtEvent *operation = &events->events[cancel_refs[index].event_index];
        size_t fragment_index = 0;
        if (resolve_operation_target(operation, &event_map, &fragment_map,
                                     event_to_fragment, &fragment_index, error) != 0)
            goto build_failed;
        operation_target[operation - events->events] = fragment_index;
        FragmentResult *fragment = &result->fragments[fragment_index];
        fragment->canceled = 1;
        if (append_string(&fragment->cancel_ids, &fragment->cancel_count,
                          &fragment->cancel_capacity,
                          operation->cancel_id && *operation->cancel_id ?
                          operation->cancel_id : operation->event_id) != 0)
            goto memory_error;
        if (operation->reason && *operation->reason &&
            append_string(&fragment->cancel_reasons, &fragment->cancel_reason_count,
                          &fragment->cancel_reason_capacity, operation->reason) != 0)
            goto memory_error;
    }
    free(revision_refs);
    free(cancel_refs);

    for (size_t fragment_index = 0; fragment_index < result->fragment_count; ++fragment_index) {
        FragmentResult *fragment = &result->fragments[fragment_index];
        size_t group_index = 0;
        if (!tt_string_map_get(&turn_map, fragment->turn_id, &group_index)) {
            GroupResult group;
            memset(&group, 0, sizeof(group));
            group.group_id = strdup(fragment->turn_id);
            group.turn_id = strdup(fragment->turn_id);
            group.first_stream_seq = fragment->source_stream_seq;
            group.start_ms = fragment->start_ms;
            group.end_ms = fragment->end_ms;
            if (!group.group_id || !group.turn_id) goto memory_error;
            if (result->group_count == result->group_capacity) {
                size_t new_capacity = result->group_capacity ? result->group_capacity * 2 : 16;
                GroupResult *new_groups = realloc(result->groups,
                                                  new_capacity * sizeof(*new_groups));
                if (!new_groups) goto memory_error;
                result->groups = new_groups;
                result->group_capacity = new_capacity;
            }
            result->groups[result->group_count++] = group;
            group_index = result->group_count - 1;
            tt_string_map_put(&turn_map, result->groups[group_index].group_id, group_index);
        }
        GroupResult *group = &result->groups[group_index];
        if (append_size(&group->member_indices, &group->member_count,
                        &group->member_capacity, fragment_index) != 0)
            goto memory_error;
        if (fragment->source_stream_seq < group->first_stream_seq)
            group->first_stream_seq = fragment->source_stream_seq;
        if (fragment->start_ms < group->start_ms) group->start_ms = fragment->start_ms;
        if (fragment->end_ms > group->end_ms) group->end_ms = fragment->end_ms;
    }

    for (size_t group_index = 0; group_index < result->group_count; ++group_index) {
        GroupResult *group = &result->groups[group_index];
        qsort_r(group->member_indices, group->member_count, sizeof(size_t),
                compare_fragment_indices, result->fragments);
        for (size_t position = 0; position < group->member_count; ++position) {
            size_t fragment_index = group->member_indices[position];
            FragmentResult *fragment = &result->fragments[fragment_index];
            fragment->group_order = position;
            if (append_string(&group->fragment_ids, &group->fragment_count,
                              &group->fragment_capacity, fragment->fragment_id) != 0)
                goto memory_error;

            size_t lane_index = 0;
            while (lane_index < group->lane_count &&
                   strcmp(group->lanes[lane_index].language, fragment->language) != 0)
                ++lane_index;
            if (lane_index == group->lane_count) {
                LaneResult lane;
                memset(&lane, 0, sizeof(lane));
                lane.language = strdup(fragment->language);
                size_t lane_id_length = strlen(fragment->turn_id) + 1 + strlen(fragment->language) + 1;
                lane.lane_id = malloc(lane_id_length);
                if (!lane.language || !lane.lane_id) goto memory_error;
                snprintf(lane.lane_id, lane_id_length, "%s|%s",
                         fragment->turn_id, fragment->language);
                if (group->lane_count == group->lane_capacity) {
                    size_t new_capacity = group->lane_capacity ? group->lane_capacity * 2 : 4;
                    LaneResult *new_lanes = realloc(group->lanes,
                                                     new_capacity * sizeof(*new_lanes));
                    if (!new_lanes) goto memory_error;
                    group->lanes = new_lanes;
                    group->lane_capacity = new_capacity;
                }
                group->lanes[group->lane_count++] = lane;
            }
            LaneResult *lane = &group->lanes[lane_index];
            if (append_size(&lane->member_indices, &lane->member_count,
                            &lane->member_capacity, fragment_index) != 0 ||
                append_string(&lane->fragment_ids, &lane->fragment_count,
                              &lane->fragment_capacity, fragment->fragment_id) != 0)
                goto memory_error;
            free(fragment->lane_id);
            fragment->lane_id = strdup(lane->lane_id);
            fragment->lane_rank = lane->fragment_count - 1;
            if (!fragment->lane_id) goto memory_error;
        }
    }

    qsort(result->groups, result->group_count, sizeof(GroupResult), compare_groups);
    for (size_t group_index = 0; group_index < result->group_count; ++group_index) {
        GroupResult *group = &result->groups[group_index];
        group->rank = group_index;
        for (size_t position = 0; position < group->member_count; ++position)
        {
            FragmentResult *fragment = &result->fragments[group->member_indices[position]];
            fragment->group_rank = group_index;
            free(fragment->group_id);
            fragment->group_id = strdup(group->group_id);
            if (!fragment->group_id) goto memory_error;
        }
    }

    for (size_t group_index = 0; group_index < result->group_count; ++group_index) {
        GroupResult *group = &result->groups[group_index];
        for (size_t lane_index = 0; lane_index < group->lane_count; ++lane_index) {
            LaneResult *lane = &group->lanes[lane_index];
            for (size_t left = 0; left < lane->member_count; ) {
                size_t right = left + 1;
                const FragmentResult *first = &result->fragments[lane->member_indices[left]];
                while (right < lane->member_count) {
                    const FragmentResult *candidate = &result->fragments[lane->member_indices[right]];
                    if (candidate->start_ms != first->start_ms ||
                        candidate->end_ms != first->end_ms) break;
                    ++right;
                }
                if (right - left >= 2) {
                    for (size_t position = left; position < right; ++position) {
                        FragmentResult *fragment =
                            &result->fragments[lane->member_indices[position]];
                        append_string(&fragment->review_reasons, &fragment->reason_count,
                                      &fragment->reason_capacity, "same_timecode_tie");
                    }
                }
                left = right;
            }
        }
    }

    for (size_t index = 0; index < result->fragment_count; ++index) {
        FragmentResult *fragment = &result->fragments[index];
        if (fragment->revision_count > 0)
            append_string(&fragment->review_reasons, &fragment->reason_count,
                          &fragment->reason_capacity, "revision_merged");
        if (fragment->boundary_role == TT_BOUNDARY_HEAD ||
            fragment->boundary_role == TT_BOUNDARY_MIDDLE ||
            fragment->boundary_role == TT_BOUNDARY_TAIL)
            append_string(&fragment->review_reasons, &fragment->reason_count,
                          &fragment->reason_capacity, "batch_boundary_cut");
        if (fragment->canceled)
            append_string(&fragment->review_reasons, &fragment->reason_count,
                          &fragment->reason_capacity, "cancel_marker");
        if (fragment->canceled) {
            fragment->decision = strdup("cancel");
        } else if (fragment->reason_count > 0) {
            fragment->review_required = 1;
            fragment->decision = strdup("review");
        } else {
            fragment->decision = strdup("accept");
        }
        if (!fragment->decision) goto memory_error;
    }

    for (size_t event_index = 0; event_index < events->count; ++event_index) {
        TtEvent *event = &events->events[event_index];
        AuditEvent audit;
        memset(&audit, 0, sizeof(audit));
        audit.pos = event->pos;
        audit.stream_seq = event->stream_seq;
        audit.batch_id = strdup(event->batch_id ? event->batch_id : "");
        audit.event_id = strdup(event->event_id ? event->event_id : "");
        audit.op_name = op_name(event->op);
        audit.turn_id = strdup(event->turn_id ? event->turn_id : "");
        audit.language = strdup(event->language ? event->language : "");
        audit.fragment_id = strdup(event->fragment_id ? event->fragment_id : "");
        audit.target_event_id = strdup(event->target_event_id ? event->target_event_id : "");
        audit.target_fragment_id = strdup(event->target_fragment_id ? event->target_fragment_id : "");
        if (!audit.batch_id || !audit.event_id || !audit.turn_id || !audit.language ||
            !audit.fragment_id || !audit.target_event_id || !audit.target_fragment_id)
            goto audit_memory_error;

        size_t fragment_index = event_to_fragment[event_index];
        if (fragment_index == SIZE_MAX) fragment_index = operation_target[event_index];
        if (fragment_index != SIZE_MAX && fragment_index < result->fragment_count) {
            FragmentResult *fragment = &result->fragments[fragment_index];
            audit.has_placement = 1;
            audit.group_id = strdup(fragment->group_id);
            audit.lane_id = strdup(fragment->lane_id ? fragment->lane_id : "");
            audit.resolved_event_id = strdup(fragment->event_id);
            audit.resolved_fragment_id = strdup(fragment->fragment_id);
            audit.group_rank = fragment->group_rank;
            audit.group_order = fragment->group_order;
            audit.lane_rank = fragment->lane_rank;
            audit.decision = strdup(fragment->decision);
            for (size_t id = 0; id < fragment->revision_count; ++id)
                append_string(&audit.revision_ids, &audit.revision_count,
                              &audit.revision_capacity, fragment->revision_ids[id]);
            for (size_t id = 0; id < fragment->cancel_count; ++id)
                append_string(&audit.cancel_ids, &audit.cancel_count,
                              &audit.cancel_capacity, fragment->cancel_ids[id]);
            if (!audit.group_id || !audit.lane_id || !audit.resolved_event_id ||
                !audit.resolved_fragment_id || !audit.decision)
                goto audit_memory_error;
        }

        if (result->audit_count == result->audit_capacity) {
            size_t new_capacity = result->audit_capacity ? result->audit_capacity * 2 : 64;
            AuditEvent *new_audits = realloc(result->audit_events,
                                              new_capacity * sizeof(*new_audits));
            if (!new_audits) goto audit_memory_error;
            result->audit_events = new_audits;
            result->audit_capacity = new_capacity;
        }
        result->audit_events[result->audit_count++] = audit;
    }

    tt_string_map_free(&event_map);
    tt_string_map_free(&fragment_map);
    tt_string_map_free(&turn_map);
    free(event_to_fragment);
    free(operation_target);
    return result;

audit_memory_error:
    build_error(error, "out of memory while building audit records");
build_failed:
    tt_string_map_free(&event_map);
    tt_string_map_free(&fragment_map);
    tt_string_map_free(&turn_map);
    free(event_to_fragment);
    free(operation_target);
    tt_result_free(result);
    if (!error || !*error) build_error(error, "batch construction failed");
    return NULL;

fragment_memory_error:
    build_error(error, "out of memory while creating fragment");
    goto build_failed;

memory_error:
    build_error(error, "out of memory");
    goto build_failed;
}

void tt_result_free(TtResult *result) {
    if (!result) return;
    free(result->batch_id);
    for (size_t index = 0; index < result->fragment_count; ++index) {
        FragmentResult *fragment = &result->fragments[index];
        free(fragment->event_id);
        free(fragment->fragment_id);
        free(fragment->source_batch_id);
        free(fragment->turn_id);
        free(fragment->group_id);
        free(fragment->language);
        free(fragment->lane_id);
        free(fragment->channel);
        free(fragment->text);
        free_string_array(fragment->revision_ids, fragment->revision_count);
        free_string_array(fragment->cancel_ids, fragment->cancel_count);
        free_string_array(fragment->cancel_reasons, fragment->cancel_reason_count);
        free_string_array(fragment->review_reasons, fragment->reason_count);
        free(fragment->decision);
    }
    free(result->fragments);
    for (size_t index = 0; index < result->group_count; ++index) {
        GroupResult *group = &result->groups[index];
        free(group->group_id);
        free(group->turn_id);
        free_string_array(group->fragment_ids, group->fragment_count);
        free(group->member_indices);
        for (size_t lane = 0; lane < group->lane_count; ++lane) {
            free(group->lanes[lane].lane_id);
            free(group->lanes[lane].language);
            free_string_array(group->lanes[lane].fragment_ids,
                              group->lanes[lane].fragment_count);
            free(group->lanes[lane].member_indices);
        }
        free(group->lanes);
    }
    free(result->groups);
    for (size_t index = 0; index < result->audit_count; ++index) {
        AuditEvent *audit = &result->audit_events[index];
        free(audit->batch_id);
        free(audit->event_id);
        free(audit->turn_id);
        free(audit->language);
        free(audit->group_id);
        free(audit->lane_id);
        free(audit->fragment_id);
        free(audit->target_event_id);
        free(audit->target_fragment_id);
        free(audit->resolved_event_id);
        free(audit->resolved_fragment_id);
        free(audit->decision);
        free_string_array(audit->revision_ids, audit->revision_count);
        free_string_array(audit->cancel_ids, audit->cancel_count);
    }
    free(result->audit_events);
    free(result);
}

TtResult *tt_process_path(const char *path, TtMode mode, char **error_message) {
    TtEventArray events;
    tt_event_array_init(&events);
    char *parse_error = NULL;
    if (tt_parse_jsonl_file(path, &events, &parse_error) != 0) {
        if (error_message) *error_message = parse_error;
        else free(parse_error);
        return NULL;
    }
    char *build_error_message = NULL;
    TtResult *result = tt_build_result(&events, mode, &build_error_message);
    tt_event_array_free(&events);
    if (!result) {
        if (error_message) *error_message = build_error_message;
        else free(build_error_message);
        return NULL;
    }
    return result;
}

const char *tt_result_batch_id(const TtResult *result) {
    return result ? result->batch_id : "";
}

size_t tt_result_input_events(const TtResult *result) {
    return result ? result->input_events : 0;
}

size_t tt_result_fragment_count(const TtResult *result) {
    return result ? result->fragment_count : 0;
}

size_t tt_result_group_count(const TtResult *result) {
    return result ? result->group_count : 0;
}

static void write_quoted(FILE *file, const char *value) {
    char *quoted = tt_json_quote(value ? value : "");
    fputs(quoted ? quoted : "\"\"", file);
    free(quoted);
}

static void write_string_array(FILE *file, char *const *values, size_t count) {
    fputc('[', file);
    for (size_t index = 0; index < count; ++index) {
        if (index) fputc(',', file);
        write_quoted(file, values[index]);
    }
    fputc(']', file);
}

static void write_fragment_json(FILE *file, const FragmentResult *fragment) {
    fputc('{', file);
    fprintf(file, "\"event_id\":"); write_quoted(file, fragment->event_id);
    fprintf(file, ",\"fragment_id\":"); write_quoted(file, fragment->fragment_id);
    fprintf(file, ",\"source_batch_id\":"); write_quoted(file, fragment->source_batch_id);
    fprintf(file, ",\"source_pos\":%zu", fragment->source_pos);
    fprintf(file, ",\"source_stream_seq\":%lld", (long long)fragment->source_stream_seq);
    fprintf(file, ",\"source_seq\":%lld", (long long)fragment->source_seq);
    fprintf(file, ",\"turn_id\":"); write_quoted(file, fragment->turn_id);
    fprintf(file, ",\"group_id\":"); write_quoted(file, fragment->group_id ? fragment->group_id : fragment->turn_id);
    fprintf(file, ",\"group_rank\":%zu", fragment->group_rank);
    fprintf(file, ",\"group_order\":%zu", fragment->group_order);
    fprintf(file, ",\"language\":"); write_quoted(file, fragment->language);
    fprintf(file, ",\"lane_id\":"); write_quoted(file, fragment->lane_id);
    fprintf(file, ",\"lane_rank\":%zu", fragment->lane_rank);
    fprintf(file, ",\"channel\":"); write_quoted(file, fragment->channel);
    fprintf(file, ",\"boundary_role\":\"%s\"", boundary_name(fragment->boundary_role));
    fprintf(file, ",\"piece_index\":%lld", (long long)fragment->piece_index);
    fprintf(file, ",\"piece_count\":%lld", (long long)fragment->piece_count);
    fprintf(file, ",\"original_start_ms\":%lld", (long long)fragment->original_start_ms);
    fprintf(file, ",\"original_end_ms\":%lld", (long long)fragment->original_end_ms);
    fprintf(file, ",\"start_ms\":%lld", (long long)fragment->start_ms);
    fprintf(file, ",\"end_ms\":%lld", (long long)fragment->end_ms);
    fprintf(file, ",\"text\":"); write_quoted(file, fragment->text);
    fprintf(file, ",\"revision_ids\":"); write_string_array(file, fragment->revision_ids, fragment->revision_count);
    fprintf(file, ",\"cancel_ids\":"); write_string_array(file, fragment->cancel_ids, fragment->cancel_count);
    fprintf(file, ",\"cancel_reasons\":"); write_string_array(file, fragment->cancel_reasons, fragment->cancel_reason_count);
    fprintf(file, ",\"canceled\":%s", fragment->canceled ? "true" : "false");
    fprintf(file, ",\"review_required\":%s", fragment->review_required ? "true" : "false");
    fprintf(file, ",\"review_reasons\":"); write_string_array(file, fragment->review_reasons, fragment->reason_count);
    fprintf(file, ",\"decision\":"); write_quoted(file, fragment->decision);
    fputc('}', file);
}

static void write_audit_json(FILE *file, const AuditEvent *audit) {
    fputc('{', file);
    fprintf(file, "\"pos\":%zu", audit->pos);
    fprintf(file, ",\"stream_seq\":%lld", (long long)audit->stream_seq);
    fprintf(file, ",\"batch_id\":"); write_quoted(file, audit->batch_id);
    fprintf(file, ",\"event_id\":"); write_quoted(file, audit->event_id);
    fprintf(file, ",\"op\":"); write_quoted(file, audit->op_name);
    fprintf(file, ",\"turn_id\":"); write_quoted(file, audit->turn_id);
    fprintf(file, ",\"language\":"); write_quoted(file, audit->language);
    fprintf(file, ",\"group_id\":"); write_quoted(file, audit->group_id);
    fprintf(file, ",\"lane_id\":"); write_quoted(file, audit->lane_id);
    fprintf(file, ",\"fragment_id\":"); write_quoted(file, audit->fragment_id);
    fprintf(file, ",\"target_event_id\":"); write_quoted(file, audit->target_event_id);
    fprintf(file, ",\"target_fragment_id\":"); write_quoted(file, audit->target_fragment_id);
    fprintf(file, ",\"resolved_event_id\":"); write_quoted(file, audit->resolved_event_id);
    fprintf(file, ",\"resolved_fragment_id\":"); write_quoted(file, audit->resolved_fragment_id);
    fprintf(file, ",\"has_placement\":%s", audit->has_placement ? "true" : "false");
    fprintf(file, ",\"group_rank\":%zu", audit->group_rank);
    fprintf(file, ",\"group_order\":%zu", audit->group_order);
    fprintf(file, ",\"lane_rank\":%zu", audit->lane_rank);
    fprintf(file, ",\"revision_ids\":"); write_string_array(file, audit->revision_ids, audit->revision_count);
    fprintf(file, ",\"cancel_ids\":"); write_string_array(file, audit->cancel_ids, audit->cancel_count);
    fprintf(file, ",\"decision\":"); write_quoted(file, audit->decision);
    fputc('}', file);
}

static char *render_result_json(const TtResult *result) {
    char *buffer = NULL;
    size_t size = 0;
    FILE *file = open_memstream(&buffer, &size);
    if (!file) return NULL;

    fputs("{\"schema\":\"ttsub.result/v1\",\"mode\":\"", file);
    fputs(result->mode == TT_MODE_NAIVE ? "naive" : "fast", file);
    fprintf(file, "\",\"naive_checksum\":%llu", (unsigned long long)result->naive_checksum);
    fprintf(file, ",\"batch_id\":"); write_quoted(file, result->batch_id);
    fprintf(file, ",\"batch_seq\":%lld", (long long)result->batch_seq);
    fprintf(file, ",\"input_events\":%zu", result->input_events);
    fprintf(file, ",\"fragment_count\":%zu", result->fragment_count);
    fprintf(file, ",\"group_count\":%zu", result->group_count);
    fputs(",\"groups\":[", file);
    for (size_t group_index = 0; group_index < result->group_count; ++group_index) {
        const GroupResult *group = &result->groups[group_index];
        if (group_index) fputc(',', file);
        fputc('{', file);
        fprintf(file, "\"group_id\":"); write_quoted(file, group->group_id);
        fprintf(file, ",\"turn_id\":"); write_quoted(file, group->turn_id);
        fprintf(file, ",\"group_rank\":%zu", group->rank);
        fprintf(file, ",\"first_stream_seq\":%lld", (long long)group->first_stream_seq);
        fprintf(file, ",\"start_ms\":%lld", (long long)group->start_ms);
        fprintf(file, ",\"end_ms\":%lld", (long long)group->end_ms);
        fputs(",\"fragment_ids\":", file);
        write_string_array(file, group->fragment_ids, group->fragment_count);
        fputs(",\"lanes\":[", file);
        for (size_t lane_index = 0; lane_index < group->lane_count; ++lane_index) {
            const LaneResult *lane = &group->lanes[lane_index];
            if (lane_index) fputc(',', file);
            fputc('{', file);
            fprintf(file, "\"lane_id\":"); write_quoted(file, lane->lane_id);
            fprintf(file, ",\"language\":"); write_quoted(file, lane->language);
            fputs(",\"fragment_ids\":", file);
            write_string_array(file, lane->fragment_ids, lane->fragment_count);
            fputc('}', file);
        }
        fputc(']', file);
        fputc('}', file);
    }
    fputs("],\"fragments\":[", file);
    for (size_t index = 0; index < result->fragment_count; ++index) {
        if (index) fputc(',', file);
        write_fragment_json(file, &result->fragments[index]);
    }
    fputs("],\"audit_events\":[", file);
    for (size_t index = 0; index < result->audit_count; ++index) {
        if (index) fputc(',', file);
        write_audit_json(file, &result->audit_events[index]);
    }
    fputs("]}", file);
    if (fclose(file) != 0) {
        free(buffer);
        return NULL;
    }
    return buffer;
}

char *tt_result_to_json(const TtResult *result) {
    if (!result) return strdup("null");
    return render_result_json(result);
}

int tt_result_write_json(const TtResult *result, const char *path, char **error_message) {
    char *json = tt_result_to_json(result);
    if (!json) {
        build_error(error_message, "failed to serialize result");
        return -1;
    }
    FILE *file = fopen(path, "w");
    if (!file) {
        build_error(error_message, "cannot write result '%s': %s", path, strerror(errno));
        free(json);
        return -1;
    }
    if (fputs(json, file) == EOF || fclose(file) != 0) {
        build_error(error_message, "failed writing result '%s': %s", path, strerror(errno));
        free(json);
        return -1;
    }
    free(json);
    return 0;
}

static char *fragment_record_json(const FragmentResult *fragment) {
    char *buffer = NULL;
    size_t size = 0;
    FILE *file = open_memstream(&buffer, &size);
    if (!file) return NULL;
    write_fragment_json(file, fragment);
    fclose(file);
    return buffer;
}

static char *audit_record_json(const AuditEvent *audit) {
    char *buffer = NULL;
    size_t size = 0;
    FILE *file = open_memstream(&buffer, &size);
    if (!file) return NULL;
    write_audit_json(file, audit);
    fclose(file);
    return buffer;
}

int tt_result_append_ledger(const TtResult *result, const char *path, char **error_message) {
    FILE *ledger = fopen(path, "a");
    if (!ledger) {
        build_error(error_message, "cannot open ledger '%s': %s", path, strerror(errno));
        return -1;
    }
    for (size_t index = 0; index < result->fragment_count; ++index) {
        char *record = fragment_record_json(&result->fragments[index]);
        if (!record) goto write_error;
        fputs("{\"record_type\":\"fragment\",\"batch_id\":", ledger);
        write_quoted(ledger, result->batch_id);
        fputs(",\"fragment\":", ledger);
        fputs(record, ledger);
        fputs("}\n", ledger);
        free(record);
    }
    for (size_t index = 0; index < result->audit_count; ++index) {
        char *record = audit_record_json(&result->audit_events[index]);
        if (!record) goto write_error;
        fputs("{\"record_type\":\"event\",\"batch_id\":", ledger);
        write_quoted(ledger, result->batch_id);
        fputs(",\"event\":", ledger);
        fputs(record, ledger);
        fputs("}\n", ledger);
        free(record);
    }
    if (fflush(ledger) != 0 || ferror(ledger)) goto write_error;
    if (fclose(ledger) != 0) {
        ledger = NULL;
        build_error(error_message, "failed closing ledger '%s': %s", path, strerror(errno));
        return -1;
    }
    return 0;

write_error:
    build_error(error_message, "failed appending ledger '%s': %s", path, strerror(errno));
    if (ledger) fclose(ledger);
    return -1;
}

const char *tt_version(void) {
    return TT_VERSION;
}

int tt_naive_benchmark_path(const char *path, uint64_t *checksum,
                            size_t *event_count, char **error_message) {
    TtEventArray events;
    tt_event_array_init(&events);
    char *parse_error = NULL;
    if (tt_parse_jsonl_file(path, &events, &parse_error) != 0) {
        if (error_message) *error_message = parse_error;
        else free(parse_error);
        return -1;
    }
    if (event_count) *event_count = events.count;
    uint64_t result = run_naive_regroup_baseline(&events);
    tt_event_array_free(&events);
    if (checksum) *checksum = result;
    return 0;
}
