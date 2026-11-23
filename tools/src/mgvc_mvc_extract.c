/*
 * Decode synchronized MVC views to raw planar 8-bit 4:2:0.
 *
 * This small executable links the pinned mvc-source core (which in turn
 * statically links edge264-mvc). It opens the demuxed base and dependent
 * elementary streams twice, once per view; mvc-source's on-disk index cache
 * keeps the second open inexpensive. It does not write or modify either input.
 */
#include <errno.h>
#include <inttypes.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "mvcsource.h"

static void progress(void *ctx, int64_t done, int64_t total) {
    int *last = (int *)ctx;
    int pct = total > 0 ? (int)((done * 100) / total) : 100;
    if (pct != *last) {
        fprintf(stderr, "index %d%%\n", pct);
        *last = pct;
    }
}

static int write_frame(FILE *fh, const uint8_t *y, const uint8_t *u, const uint8_t *v,
                       int width, int height) {
    size_t ys = (size_t)width * (size_t)height;
    size_t cs = (size_t)(width / 2) * (size_t)(height / 2);
    if (fwrite(y, 1, ys, fh) != ys || fwrite(u, 1, cs, fh) != cs || fwrite(v, 1, cs, fh) != cs) {
        return -1;
    }
    return 0;
}

static MvcSource *open_tab(const char *base, const char *dep,
                            int *progress_last, char *err, size_t errsize) {
    return mvc_open2(base, dep, -1, MVC_TAB, 0, 24000, 1001, 512,
                     progress, progress_last, err, errsize);
}

int main(int argc, char **argv) {
    if (argc < 7) {
        fprintf(stderr, "usage: %s base.264 dependent.mvc base.yuv dependent.yuv info.json frames\n", argv[0]);
        return 2;
    }
    const char *base_path = argv[1];
    const char *dep_path = argv[2];
    const char *base_out = argv[3];
    const char *dep_out = argv[4];
    const char *info_out = argv[5];
    int max_frames = atoi(argv[6]); /* 0 = all */
    if (max_frames < 0) max_frames = 0;

    char err[1024] = {0};
    int progress_last = -1;
    MvcSource *mvc = open_tab(base_path, dep_path, &progress_last, err, sizeof err);
    if (!mvc) {
        fprintf(stderr, "MVC open failed: %s\n", err[0] ? err : "unknown error");
        return 1;
    }
    const MvcInfo *info = mvc_info(mvc);
    if (!info || !info->is_mvc || info->base_width <= 0 || info->base_height <= 0 ||
        info->width != info->base_width || info->height != info->base_height * 2) {
        fprintf(stderr, "invalid MVC stream info\n");
        mvc_close(mvc);
        return 1;
    }
    const int width = info->base_width;
    const int height = info->base_height;
    const int cwidth = width / 2;
    const int cheight = height / 2;
    size_t ys = (size_t)width * (size_t)height;
    size_t cs = (size_t)cwidth * (size_t)cheight;
    uint8_t *y = malloc(ys * 2), *u = malloc(cs * 2), *v = malloc(cs * 2);
    if (!y || !u || !v) {
        fprintf(stderr, "out of memory\n");
        free(y); free(u); free(v);
        mvc_close(mvc);
        return 1;
    }

    FILE *fb = fopen(base_out, "wb");
    FILE *fd = fopen(dep_out, "wb");
    FILE *fi = fopen(info_out, "wb");
    if (!fb || !fd || !fi) {
        fprintf(stderr, "cannot open output: %s\n", strerror(errno));
        if (fb) fclose(fb); if (fd) fclose(fd); if (fi) fclose(fi);
        mvc_close(mvc);
        free(y); free(u); free(v);
        return 1;
    }
    fprintf(fi, "{\"width\":%d,\"height\":%d,\"fps_num\":%" PRId64 ",\"fps_den\":%" PRId64 ",\"stream_frames\":%d,\"is_mvc\":%d,\"frames_decoded\":0}\n",
            width, height, info->fps_num, info->fps_den, info->num_frames, info->is_mvc);
    fclose(fi);

    int frames = 0;
    for (; info->num_frames <= 0 || frames < info->num_frames; frames++) {
        if (max_frames > 0 && frames >= max_frames) break;
        if (mvc_get_frame(mvc, frames, y, width, u, cwidth, v, cwidth, err, sizeof err)) {
            fprintf(stderr, "MVC frame %d failed: %s\n", frames, err);
            break;
        }
        if (write_frame(fb, y, u, v, width, height) ||
            write_frame(fd, y + ys, u + cs, v + cs, width, height)) {
            fprintf(stderr, "write failed at frame %d\n", frames);
            break;
        }
        if ((frames + 1) % 100 == 0) fprintf(stderr, "decoded %d frames\n", frames + 1);
    }
    fclose(fb); fclose(fd);
    fi = fopen(info_out, "wb");
    if (fi) {
        fprintf(fi, "{\"width\":%d,\"height\":%d,\"fps_num\":%" PRId64 ",\"fps_den\":%" PRId64 ",\"stream_frames\":%d,\"is_mvc\":%d,\"frames_decoded\":%d}\n",
                width, height, info->fps_num, info->fps_den, info->num_frames, info->is_mvc, frames);
        fclose(fi);
    }
    mvc_close(mvc);
    free(y); free(u); free(v);
    fprintf(stderr, "frames_decoded=%d width=%d height=%d\n", frames, width, height);
    return frames > 0 ? 0 : 1;
}
