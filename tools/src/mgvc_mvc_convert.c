/*
 * Decode synchronized MVC views and stream Panasonic fixed-N MGVC reconstruction.
 *
 * Fixed 12-bit formula (US9392246B2 paragraphs 0188-0192):
 *   correction = enhancement - 127
 *   output = (base << 4) + (correction << max(shift_b - 8, 0))
 *
 * Shift maps are deliberately external evidence.  A full conversion refuses a
 * map that is not marked metadata_status=verified unless --allow-unverified is
 * supplied for diagnostic samples.
 */
#include <errno.h>
#include <inttypes.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#ifdef _WIN32
#include <fcntl.h>
#include <io.h>
#endif

#include "mvcsource.h"

typedef struct { int y, u, v, present; } FrameShift;

typedef struct {
    FrameShift *items;
    int count;
    int verified;
    char status[64];
} ShiftMap;

static void progress(void *ctx, int64_t done, int64_t total) {
    int *last = (int *)ctx;
    int pct = total > 0 ? (int)((done * 100) / total) : 100;
    if (pct != *last) {
        fprintf(stderr, "index %d%%\n", pct);
        *last = pct;
    }
}

static int ensure_shift_capacity(ShiftMap *map, int frame) {
    if (frame < map->count) return 0;
    int next = map->count ? map->count : 256;
    while (next <= frame) {
        if (next > 100000000) return -1;
        next *= 2;
    }
    FrameShift *grown = (FrameShift *)realloc(map->items, (size_t)next * sizeof *grown);
    if (!grown) return -1;
    memset(grown + map->count, 0, (size_t)(next - map->count) * sizeof *grown);
    map->items = grown;
    map->count = next;
    return 0;
}

static int load_shifts(const char *path, ShiftMap *map, char *err, size_t errsize) {
    memset(map, 0, sizeof *map);
    snprintf(map->status, sizeof map->status, "unverified");
    FILE *fh = fopen(path, "rb");
    if (!fh) {
        snprintf(err, errsize, "cannot open shift map: %s", strerror(errno));
        return -1;
    }
    char line[1024];
    int line_no = 0, entries = 0;
    while (fgets(line, sizeof line, fh)) {
        line_no++;
        char *p = line;
        while (*p == ' ' || *p == '\t') p++;
        if (!*p || *p == '\r' || *p == '\n') continue;
        if (*p == '#') {
            char *key = strstr(p, "metadata_status=");
            if (key) {
                key += strlen("metadata_status=");
                size_t n = strcspn(key, "\r\n \t");
                if (n >= sizeof map->status) n = sizeof map->status - 1;
                memcpy(map->status, key, n);
                map->status[n] = 0;
                map->verified = strcmp(map->status, "verified") == 0;
            }
            continue;
        }
        int frame = -1, y = -1, u = -1, v = -1;
        int fields = sscanf(p, "%d %d %d %d", &frame, &y, &u, &v);
        if (fields == 2) u = v = y;
        else if (fields != 4) {
            fclose(fh);
            snprintf(err, errsize, "shift map line %d needs 'frame shift' or 'frame y u v'", line_no);
            return -1;
        }
        if (frame < 0 || y < 0 || y > 12 || u < 0 || u > 12 || v < 0 || v > 12) {
            fclose(fh);
            snprintf(err, errsize, "shift map line %d has an out-of-range frame or shift (expected 0..12)", line_no);
            return -1;
        }
        if (ensure_shift_capacity(map, frame)) {
            fclose(fh);
            snprintf(err, errsize, "out of memory loading shift map");
            return -1;
        }
        map->items[frame].y = y;
        map->items[frame].u = u;
        map->items[frame].v = v;
        map->items[frame].present = 1;
        entries++;
    }
    fclose(fh);
    if (!entries) {
        snprintf(err, errsize, "shift map contains no frame entries");
        return -1;
    }
    return 0;
}

static uint16_t reconstruct(uint8_t base, uint8_t enhancement, int shift,
                            uint64_t *clip_low, uint64_t *clip_high) {
    int correction = (int)enhancement - 127;
    int value = ((int)base << 4) + (correction << (shift > 8 ? shift - 8 : 0));
    if (value < 0) { (*clip_low)++; value = 0; }
    if (value > 4095) { (*clip_high)++; value = 4095; }
    return (uint16_t)value;
}

static int convert_plane(FILE *out, const uint8_t *base, const uint8_t *enhancement,
                         uint16_t *buffer, size_t samples, int shift,
                         uint64_t *clip_low, uint64_t *clip_high,
                         int *minimum, int *maximum, uint16_t *low_nibble_mask) {
    for (size_t i = 0; i < samples; i++) {
        uint16_t value = reconstruct(base[i], enhancement[i], shift, clip_low, clip_high);
        buffer[i] = value;
        if ((int)value < *minimum) *minimum = value;
        if ((int)value > *maximum) *maximum = value;
        *low_nibble_mask |= (uint16_t)(1u << (value & 15));
    }
    return fwrite(buffer, sizeof *buffer, samples, out) == samples ? 0 : -1;
}

static MvcSource *open_tab(const char *base, const char *dep,
                            int n_threads, int *progress_last, char *err, size_t errsize) {
    return mvc_open2(base, dep, n_threads, MVC_TAB, 0, 24000, 1001, 512,
                     progress, progress_last, err, errsize);
}

static void json_string(FILE *fh, const char *text) {
    fputc('"', fh);
    for (const unsigned char *p = (const unsigned char *)text; *p; p++) {
        if (*p == '"' || *p == '\\') { fputc('\\', fh); fputc(*p, fh); }
        else if (*p == '\n') fputs("\\n", fh);
        else if (*p == '\r') fputs("\\r", fh);
        else if (*p == '\t') fputs("\\t", fh);
        else if (*p >= 0x20) fputc(*p, fh);
    }
    fputc('"', fh);
}

int main(int argc, char **argv) {
    if (argc < 7) {
        fprintf(stderr, "usage: %s base.264 dependent.mvc shifts.tsv output.yuv12le|- report.json frames [--start-frame N] [--threads N] [--allow-unverified]\n", argv[0]);
        return 2;
    }
    const char *base_path = argv[1], *dep_path = argv[2], *shift_path = argv[3];
    const char *output_path = argv[4], *report_path = argv[5];
    int max_frames = atoi(argv[6]); /* 0 = all */
    int allow_unverified = 0, start_frame = 0, n_threads = -1;
    for (int i = 7; i < argc; i++) {
        if (strcmp(argv[i], "--allow-unverified") == 0) allow_unverified = 1;
        else if (strcmp(argv[i], "--start-frame") == 0 && i + 1 < argc) start_frame = atoi(argv[++i]);
        else if (strcmp(argv[i], "--threads") == 0 && i + 1 < argc) n_threads = atoi(argv[++i]);
        else { fprintf(stderr, "unknown or incomplete option: %s\n", argv[i]); return 2; }
    }
    if (max_frames < 0 || start_frame < 0) {
        fprintf(stderr, "frames and --start-frame must be non-negative\n");
        return 2;
    }
    char err[1024] = {0};
    ShiftMap shift_map;
    if (load_shifts(shift_path, &shift_map, err, sizeof err)) {
        fprintf(stderr, "%s\n", err);
        return 1;
    }
    if (!shift_map.verified && !allow_unverified) {
        fprintf(stderr, "shift map metadata_status=%s; refusing full output without --allow-unverified\n", shift_map.status);
        free(shift_map.items);
        return 1;
    }

    int progress_last = -1;
    MvcSource *mvc = open_tab(base_path, dep_path, n_threads, &progress_last, err, sizeof err);
    if (!mvc) { fprintf(stderr, "MVC open failed: %s\n", err); free(shift_map.items); return 1; }
    const MvcInfo *info = mvc_info(mvc);
    if (!info || !info->is_mvc || info->width != info->base_width ||
        info->height != info->base_height * 2) {
        fprintf(stderr, "MVC views are missing or dimensionally inconsistent\n");
        mvc_close(mvc); free(shift_map.items); return 1;
    }
    if (start_frame >= info->num_frames) {
        fprintf(stderr, "start frame %d is outside stream frame count %d\n", start_frame, info->num_frames);
        mvc_close(mvc); free(shift_map.items); return 1;
    }
    int width = info->base_width, height = info->base_height;
    int cwidth = width / 2, cheight = height / 2;
    size_t ys = (size_t)width * height, cs = (size_t)cwidth * cheight;
    uint8_t *y = malloc(ys * 2), *u = malloc(cs * 2), *v = malloc(cs * 2);
    uint16_t *packed = malloc(ys * sizeof *packed);
    if (!y || !u || !v || !packed) {
        fprintf(stderr, "out of memory allocating frame buffers\n");
        free(y); free(u); free(v); free(packed);
        mvc_close(mvc); free(shift_map.items); return 1;
    }

    FILE *out = NULL;
    if (strcmp(output_path, "-") == 0) {
#ifdef _WIN32
        _setmode(_fileno(stdout), _O_BINARY);
#endif
        out = stdout;
    } else {
        out = fopen(output_path, "wb");
    }
    if (!out) {
        fprintf(stderr, "cannot open output: %s\n", strerror(errno));
        free(y); free(u); free(v); free(packed);
        mvc_close(mvc); free(shift_map.items); return 1;
    }

    int frames_written = 0, minimum = 4096, maximum = -1;
    uint64_t clip_low = 0, clip_high = 0;
    uint16_t low_nibble_mask = 0;
    int available = info->num_frames - start_frame;
    int limit = max_frames > 0 && max_frames < available ? max_frames : available;
    for (frames_written = 0; frames_written < limit; frames_written++) {
        int frame = start_frame + frames_written;
        if (frame >= shift_map.count || !shift_map.items[frame].present) {
            fprintf(stderr, "missing shift metadata for frame %d\n", frame);
            break;
        }
        if (mvc_get_frame(mvc, frame, y, width, u, cwidth, v, cwidth, err, sizeof err)) {
            fprintf(stderr, "MVC frame %d decode failed: %s\n", frame, err);
            break;
        }
        FrameShift sh = shift_map.items[frame];
        if (convert_plane(out, y, y + ys, packed, ys, sh.y, &clip_low, &clip_high, &minimum, &maximum, &low_nibble_mask) ||
            convert_plane(out, u, u + cs, packed, cs, sh.u, &clip_low, &clip_high, &minimum, &maximum, &low_nibble_mask) ||
            convert_plane(out, v, v + cs, packed, cs, sh.v, &clip_low, &clip_high, &minimum, &maximum, &low_nibble_mask)) {
            fprintf(stderr, "output write failed at frame %d\n", frame);
            break;
        }
        if ((frames_written + 1) % 100 == 0) fprintf(stderr, "reconstructed %d/%d frames (source frame %d)\n", frames_written + 1, limit, frame);
    }
    if (out != stdout) fclose(out); else fflush(out);

    FILE *report = fopen(report_path, "wb");
    if (report) {
        fputs("{\n  \"schema\": \"mgvc-native-conversion-v1\",\n  \"base\": ", report);
        json_string(report, base_path);
        fputs(",\n  \"enhancement\": ", report);
        json_string(report, dep_path);
        fputs(",\n  \"shift_map\": ", report);
        json_string(report, shift_path);
        fputs(",\n  \"metadata_status\": ", report);
        json_string(report, shift_map.status);
        fprintf(report,
            ",\n  \"width\": %d,\n  \"height\": %d,\n"
            "  \"fps_num\": %" PRId64 ",\n  \"fps_den\": %" PRId64 ",\n  \"stream_frames\": %d,\n  \"start_frame\": %d,\n  \"decoder_threads\": %d,\n  \"frames_written\": %d,\n"
            "  \"pixel_format\": \"yuv420p12le\",\n  \"formula\": \"(B<<4)+((E-127)<<max(b-8,0))\",\n"
            "  \"clipped_low\": %" PRIu64 ",\n  \"clipped_high\": %" PRIu64 ",\n  \"minimum\": %d,\n  \"maximum\": %d,\n"
            "  \"low_nibble_mask_hex\": \"%04x\"\n}\n",
            width, height, info->fps_num, info->fps_den, info->num_frames, start_frame, n_threads, frames_written,
            clip_low, clip_high, minimum, maximum, low_nibble_mask);
        fclose(report);
    }

    free(y); free(u); free(v); free(packed);
    mvc_close(mvc);
    free(shift_map.items);
    fprintf(stderr, "frames_written=%d start_frame=%d width=%d height=%d clipped=%" PRIu64 "\n", frames_written, start_frame, width, height, clip_low + clip_high);
    return frames_written == limit ? 0 : 1;
}
