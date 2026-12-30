/* gpu.h: layers on a graphics card, through OpenCL 1.2. Part of beam.c. The library is looked up when it is
 * asked for, so nothing has to be installed to build this. https://registry.khronos.org/OpenCL/ */
#include <dlfcn.h>

typedef struct _cl_platform_id *cl_platform_id;
typedef struct _cl_device_id *cl_device_id;
typedef struct _cl_context *cl_context;
typedef struct _cl_command_queue *cl_command_queue;
typedef struct _cl_program *cl_program;
typedef struct _cl_kernel *cl_kernel;
typedef struct _cl_mem *cl_mem;
typedef struct _cl_event *cl_event;
enum { CL_GPU = 4, CL_NAME = 0x102B, CL_LITTLE = 0x1026, CL_LOG = 0x1183, CL_RW = 1, CL_RO = 4, CL_WAIT = 1 };

#define CL_FUNCTIONS(F) \
    F(int, GetPlatformIDs, (unsigned, cl_platform_id *, unsigned *)) \
    F(int, GetDeviceIDs, (cl_platform_id, u64, unsigned, cl_device_id *, unsigned *)) \
    F(int, GetDeviceInfo, (cl_device_id, unsigned, size_t, void *, size_t *)) \
    F(cl_context, CreateContext, (const intptr_t *, unsigned, const cl_device_id *, void (*)(const char *, const void *, size_t, void *), void *, int *)) \
    F(cl_command_queue, CreateCommandQueue, (cl_context, cl_device_id, u64, int *)) \
    F(cl_program, CreateProgramWithSource, (cl_context, unsigned, const char **, const size_t *, int *)) \
    F(int, BuildProgram, (cl_program, unsigned, const cl_device_id *, const char *, void (*)(cl_program, void *), void *)) \
    F(int, GetProgramBuildInfo, (cl_program, cl_device_id, unsigned, size_t, void *, size_t *)) \
    F(cl_kernel, CreateKernel, (cl_program, const char *, int *)) \
    F(cl_mem, CreateBuffer, (cl_context, u64, size_t, void *, int *)) \
    F(int, SetKernelArg, (cl_kernel, unsigned, size_t, const void *)) \
    F(int, EnqueueNDRangeKernel, (cl_command_queue, cl_kernel, unsigned, const size_t *, const size_t *, const size_t *, unsigned, const cl_event *, cl_event *)) \
    F(int, EnqueueWriteBuffer, (cl_command_queue, cl_mem, unsigned, size_t, size_t, const void *, unsigned, const cl_event *, cl_event *)) \
    F(int, EnqueueReadBuffer, (cl_command_queue, cl_mem, unsigned, size_t, size_t, void *, unsigned, const cl_event *, cl_event *)) \
    F(int, Finish, (cl_command_queue))

typedef struct {
#define F(type, name, args) type (*name) args;
    CL_FUNCTIONS(F)
#undef F
    cl_command_queue queue;
    cl_kernel expand, follow;
    cl_mem rom, pads, states, next, child, pick;
    Child *children;
    size_t width, chunk;
} Gpu;

static void cl_ok(int e, const char *what) { if (e) { fprintf(stderr, "beam: the graphics card refuses to %s (%d)\n", what, e); exit(2); } }
static cl_mem gpu_buffer(Gpu *g, cl_context ctx, u64 how, size_t bytes, const void *from) {
    int e;
    cl_mem m = g->CreateBuffer(ctx, how, bytes, 0, &e);
    cl_ok(e, "give memory: try a smaller --width");
    if (from) cl_ok(g->EnqueueWriteBuffer(g->queue, m, CL_WAIT, 0, bytes, from, 0, 0, 0), "take data");
    return m;
}

/* The kernels' text is in $ROUTE_KERNEL, one file with everything in it. */
static Gpu *gpu_open(size_t width) {
    Gpu *g = calloc(1, sizeof *g);
    void *lib = dlopen("libOpenCL.so.1", RTLD_NOW);
    if (!lib) lib = dlopen("/System/Library/Frameworks/OpenCL.framework/OpenCL", RTLD_NOW);
    if (!lib) die("no OpenCL library here");
#define F(type, name, args) if (!(g->name = (type (*) args)dlsym(lib, "cl" #name))) die("the OpenCL library lacks cl" #name);
    CL_FUNCTIONS(F)
#undef F
    cl_platform_id platform[8];
    cl_device_id dev = 0;
    unsigned n = 0, one = 0;
    cl_ok(g->GetPlatformIDs(8, platform, &n), "say what it is");
    for (unsigned i = 0; i < n && i < 8 && !dev; i++) if (g->GetDeviceIDs(platform[i], CL_GPU, 1, &dev, &one)) dev = 0;
    if (!dev) die("no graphics card with OpenCL");
    char name[256] = "";
    int e, little = 0;
    g->GetDeviceInfo(dev, CL_NAME, sizeof name - 1, name, 0);
    g->GetDeviceInfo(dev, CL_LITTLE, sizeof little, &little, 0);
    if (!little) die("the graphics card has another byte order");
    cl_context ctx = g->CreateContext(0, 1, &dev, 0, 0, &e); cl_ok(e, "start");
    g->queue = g->CreateCommandQueue(ctx, dev, 0, &e); cl_ok(e, "start");
    const char *path = getenv("ROUTE_KERNEL");
    FILE *f = path ? fopen(path, "rb") : 0;
    if (!f) die("no kernel text: set ROUTE_KERNEL");
    fseek(f, 0, SEEK_END);
    const size_t size = (size_t)ftell(f);
    char *text = malloc(size + 1);
    rewind(f);
    if (fread(text, 1, size, f) != size) die("cannot read the kernel text");
    text[size] = 0;
    fclose(f);
    const double t = now();
    const char *texts[1] = {text};
    cl_program p = g->CreateProgramWithSource(ctx, 1, texts, &size, &e); cl_ok(e, "take the kernels");
    if (g->BuildProgram(p, 1, &dev, "-cl-std=CL1.2", 0, 0)) {
        static char log[1 << 16];
        g->GetProgramBuildInfo(p, dev, CL_LOG, sizeof log - 1, log, 0);
        fprintf(stderr, "%.4000s\n", log);
        die("the kernels don't compile");
    }
    g->expand = g->CreateKernel(p, "expand_all", &e); cl_ok(e, "find a kernel");
    g->follow = g->CreateKernel(p, "follow_all", &e); cl_ok(e, "find a kernel");
    fprintf(stderr, "beam: %s, kernels ready after %.1f s\n", name, now() - t);
    g->width = width;
    const char *chunk = getenv("ROUTE_CHUNK");
    g->chunk = chunk ? strtoull(chunk, 0, 0) : 32768;
    /* $ROUTE_CARD_ROM: the same game with the card's own numbers for its blocks */
    static RtRom card;
    card = rom;
    if (getenv("ROUTE_CARD_ROM")) {
        f = fopen(getenv("ROUTE_CARD_ROM"), "rb");
        if (!f || fread(&card, sizeof card, 1, f) != 1) die("cannot read the card's ROM file");
        fclose(f);
    }
    g->rom = gpu_buffer(g, ctx, CL_RO, sizeof card, &card);
    g->pads = gpu_buffer(g, ctx, CL_RO, sizeof pads, pads);
    g->states = gpu_buffer(g, ctx, CL_RW, width * sizeof(RtState), 0);
    g->next = gpu_buffer(g, ctx, CL_RW, width * sizeof(RtState), 0);
    g->child = gpu_buffer(g, ctx, CL_RW, (g->chunk < width ? g->chunk : width) * inputs * sizeof(Child), 0);
    g->pick = gpu_buffer(g, ctx, CL_RO, width * sizeof(Pick), 0);
    g->children = room(width * inputs * sizeof(Child));
    return g;
}
static Child *gpu_children(Gpu *g) { return g->children; }
static void gpu_put(Gpu *g, const RtState *s) { cl_ok(g->EnqueueWriteBuffer(g->queue, g->states, CL_WAIT, 0, sizeof *s, s, 0, 0, 0), "take the start"); }

static void gpu_expand(Gpu *g, Layer *l) {
    const u32 n = inputs;
    cl_ok(g->SetKernelArg(g->expand, 0, sizeof(cl_mem), &g->rom) | g->SetKernelArg(g->expand, 1, sizeof(cl_mem), &g->states) | g->SetKernelArg(g->expand, 2, sizeof(cl_mem), &g->pads)
          | g->SetKernelArg(g->expand, 3, 4, &n) | g->SetKernelArg(g->expand, 4, sizeof(cl_mem), &g->child), "take arguments");
    for (size_t at = 0; at < l->n; at += g->chunk) {
        const size_t some = l->n - at < g->chunk ? l->n - at : g->chunk;
        cl_ok(g->EnqueueNDRangeKernel(g->queue, g->expand, 1, &at, &some, 0, 0, 0, 0), "play states on");
        cl_ok(g->EnqueueReadBuffer(g->queue, g->child, CL_WAIT, 0, some * n * sizeof(Child), l->child + at * n, 0, 0, 0), "give the children");
    }
}
static void gpu_follow(Gpu *g, Layer *l) {
    if (l->picked) {
        cl_ok(g->EnqueueWriteBuffer(g->queue, g->pick, CL_WAIT, 0, l->picked * sizeof(Pick), l->pick, 0, 0, 0), "take the winners");
        cl_ok(g->SetKernelArg(g->follow, 0, sizeof(cl_mem), &g->rom) | g->SetKernelArg(g->follow, 1, sizeof(cl_mem), &g->states) | g->SetKernelArg(g->follow, 2, sizeof(cl_mem), &g->pads)
              | g->SetKernelArg(g->follow, 3, sizeof(cl_mem), &g->pick) | g->SetKernelArg(g->follow, 4, sizeof(cl_mem), &g->next), "take arguments");
        for (size_t at = 0; at < l->picked; at += g->chunk) {
            const size_t some = l->picked - at < g->chunk ? l->picked - at : g->chunk;
            cl_ok(g->EnqueueNDRangeKernel(g->queue, g->follow, 1, &at, &some, 0, 0, 0, 0), "play the winners again");
            cl_ok(g->Finish(g->queue), "finish");
        }
    }
    cl_mem x = g->states; g->states = g->next; g->next = x;
}
static void gpu_close(Gpu *g) { g->Finish(g->queue); free(g); }
