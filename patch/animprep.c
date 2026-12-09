/* Decode a bounded GIF off the UI thread. Produce native JPEG frames and
 * upright previews. The active internal slot changes only after a complete save. */
#include "anim_compat.h"
#define STB_IMAGE_IMPLEMENTATION
#define STBI_ONLY_GIF
#define STBI_NO_STDIO
#define STBI_NO_LINEAR
#define STBI_NO_HDR
#define STBI_NO_SIMD
#define STBI_NO_THREAD_LOCALS
#define STBI_ASSERT(x) ((void)0)
#define STBI_MAX_DIMENSIONS 1024
#include "stb_image_gif.h"
#define NDEBUG
#define TJE_IMPLEMENTATION
#include "tiny_jpeg.h"

#ifndef Q2_ANIM_TMP
#define Q2_ANIM_TMP "/tmp/q2-startup-preview"
#endif
#ifndef Q2_ANIM_DATA
#define Q2_ANIM_DATA "/mnt/data"
#endif
#define TMP Q2_ANIM_TMP
#define CHOICE Q2_ANIM_DATA "/startup-choice"
#define MAX_FILE (1024u*1024)
#define MAX_FRAMES 90
#define OUTPUT_FRAMES 30
#define FRAME_MS 100
#define MAX_PIXELS 12000000u
#define MAX_OUTPUT (8u*1024*1024)
#define PW 224
#define PH 192
#define UW 375
#define UH 320

static unsigned char *load(const char *path, unsigned cap, unsigned *n) {
    *n=0;
    FILE *f=fopen(path,"rb");
    if (!f) return 0;
    unsigned char *b=malloc(cap+1);
    if (b) *n=(unsigned)fread(b,1,cap+1,f);
    int ok=b && *n && *n<=cap && !ferror(f);
    fclose(f);
    if (!ok) { free(b); return 0; }
    return b;
}
static unsigned le16(const unsigned char *b) { return b[0]+256u*b[1]; }
static int blocks(const unsigned char *b,unsigned n,unsigned *pos) {
    while (*pos<n) {
        unsigned k=b[(*pos)++];
        if (!k) return 1;
        if (k>n-*pos) return 0;
        *pos+=k;
    }
    return 0;
}
/* Cap all frame allocations before stb decodes anything. */
static int preflight(const unsigned char *b,unsigned n) {
    if (n<14 || (memcmp(b,"GIF87a",6)&&memcmp(b,"GIF89a",6))) return 0;
    unsigned w=le16(b+6), h=le16(b+8), frames=0, p=13;
    if (!w||!h||w>1024||h>1024) return 0;
    if (b[10]&128) p+=3u<<(1+(b[10]&7));
    while (p<n) {
        unsigned tag=b[p++];
        if (tag==0x3b) return frames>=2 && p==n;
        if (tag==0x21) {
            if (p>=n) return 0;
            ++p;
            if (!blocks(b,n,&p)) return 0;
            continue;
        }
        if (tag!=0x2c||n-p<10) return 0;
        unsigned x=le16(b+p), y=le16(b+p+2), fw=le16(b+p+4), fh=le16(b+p+6), flag=b[p+8];
        p+=9;
        if (!fw||!fh||x+fw>w||y+fh>h||++frames>MAX_FRAMES||w*h*frames>MAX_PIXELS) return 0;
        if (flag&128) p+=3u<<(1+(flag&7));
        if (p>=n||b[p]<2||b[p]>8) return 0;
        ++p;
        if (!blocks(b,n,&p)) return 0;
    }
    return 0;
}
static void framepath(char *out,size_t len,const char *dir,const char *kind,int i) {
    snprintf(out,len,"%s/%s-%03d.jpg",dir,kind,i);
}
static int save(const char *path,const void *b,unsigned n,int durable) {
    FILE *f=fopen(path,"wb");
    if (!f) return 0;
    int ok=fwrite(b,1,n,f)==n && !fflush(f) && !ferror(f);
    if (ok&&durable) ok=!fsync(fileno(f));
    if (fclose(f)) ok=0;
    return ok;
}
struct output { FILE *f; unsigned n; int ok; };
static void emit(void *ctx,void *data,int n) {
    struct output *o=ctx;
    if (n<0||(unsigned)n>MAX_FILE-o->n) { o->ok=0; return; }
    if (o->ok) o->ok=fwrite(data,1,(size_t)n,o->f)==(size_t)n;
    o->n+=(unsigned)n;
}
static int jpeg(const char *path,const unsigned char *rgb,int w,int h,unsigned *total) {
    struct output o={fopen(path,"wb"),0,1};
    if (!o.f) return 0;
    int ok=tje_encode_with_func(emit,&o,3,w,h,3,rgb)&&o.ok&&!fflush(o.f)&&!ferror(o.f);
    if (fclose(o.f)) ok=0;
    *total+=o.n;
    return ok&&o.n&&*total<=MAX_OUTPUT;
}
/* Bilinear fit to the landscape display, composited over black. */
static void fit(unsigned char *out,const unsigned char *in,int w,int h) {
    int fw=UW,fh=UH,portrait=w==UH&&h==UW;
    /* Most Q2 animations already have screen dimensions. Avoid per-pixel
     * interpolation and division in this common path. */
    if (w==UW&&h==UH) {
        for (unsigned i=0;i<UW*UH;++i) {
            const unsigned char *src=in+4*i;
            unsigned char *dst=out+3*i;
            if (src[3]==255) { dst[0]=src[0]; dst[1]=src[1]; dst[2]=src[2]; }
            else for (int k=0;k<3;++k) dst[k]=(unsigned char)((unsigned)src[k]*src[3]/255);
        }
        return;
    }
    if (!portrait) {
        if (w*UH>h*UW) fh=h*UW/w;
        else fw=w*UH/h;
    }
    if (!fw) fw=1;
    if (!fh) fh=1;
    memset(out,0,UW*UH*3);
    for (int y=0;y<fh;++y) for (int x=0;x<fw;++x) {
        unsigned char *d=out+3*((y+(UH-fh)/2)*UW+x+(UW-fw)/2);
        if (portrait) {
            const unsigned char *s=in+4*(x*w+(UH-1-y));
            for (int c=0;c<3;++c) d[c]=(unsigned char)((unsigned)s[c]*s[3]/255);
            continue;
        }
        unsigned u=(unsigned)x*(unsigned)(w-1)*256u/(unsigned)(fw>1?fw-1:1);
        unsigned v=(unsigned)y*(unsigned)(h-1)*256u/(unsigned)(fh>1?fh-1:1);
        unsigned sx=u>>8,sy=v>>8,dx=u&255,dy=v&255;
        unsigned sx1=sx+1<(unsigned)w?sx+1:sx,sy1=sy+1<(unsigned)h?sy+1:sy;
        const unsigned char *a=in+4*(sy*(unsigned)w+sx),*b=in+4*(sy*(unsigned)w+sx1);
        const unsigned char *c=in+4*(sy1*(unsigned)w+sx),*e=in+4*(sy1*(unsigned)w+sx1);
        for (int k=0;k<3;++k) {
            unsigned top=(a[k]*a[3]*(256-dx)+b[k]*b[3]*dx)/256;
            unsigned bot=(c[k]*c[3]*(256-dx)+e[k]*e[3]*dx)/256;
            d[k]=(unsigned char)((top*(256-dy)+bot*dy)/(256*255));
        }
    }
}

/* Decode one frame at a time. Save only the last non-restore-to-previous
 * canvas for GIF disposal 3, following stb's animated loader. */
struct decoder {
    stbi__context input;
    stbi__gif *gif;
    unsigned char *saved;
    int comp;
};
static int decoder_open(struct decoder *dec,const unsigned char *b,unsigned n) {
    memset(dec,0,sizeof *dec);
    if (!preflight(b,n)) return 0;
    dec->gif=calloc(1,sizeof *dec->gif);
    if (!dec->gif) return 0;
    stbi__start_mem(&dec->input,b,(int)n);
    return 1;
}
static void decoder_close(struct decoder *dec) {
    if (dec->gif) free(dec->gif->out);
    free(dec->gif); free(dec->saved);
}
/* 1 frame, 0 end, -1 corrupt. The caller consumes pixels before next(). */
static int next(struct decoder *dec,unsigned char **pixels,int *ms) {
    stbi__gif *g=dec->gif;
    *pixels=stbi__gif_load_next(&dec->input,g,&dec->comp,4,dec->saved);
    if (!*pixels) return -1;
    if (*pixels==(unsigned char *)&dec->input) return 0;
    if ((g->eflags&0x1c)!=0x0c) {
        unsigned bytes=(unsigned)g->w*(unsigned)g->h*4;
        if (!dec->saved) dec->saved=malloc(bytes);
        if (!dec->saved) return -1;
        memcpy(dec->saved,*pixels,bytes);
    }
    *ms=g->delay>0?g->delay:100;
    if (*ms<20) *ms=20;
    if (*ms>3000) *ms=3000;
    return 1;
}
static void resize_rgb(unsigned char *out,int width,int height,const unsigned char *upright) {
        for (int y=0;y<height;++y) for (int x=0;x<width;++x) {
            unsigned u=(unsigned)x*(UW-1)*256u/(width-1),v=(unsigned)y*(UH-1)*256u/(height-1);
            unsigned sx=u>>8,sy=v>>8,dx=u&255,dy=v&255;
            unsigned sx1=sx<UW-1?sx+1:sx,sy1=sy<UH-1?sy+1:sy;
            for (unsigned k=0;k<3;++k) {
                unsigned a=upright[3*(sy*UW+sx)+k]*(256-dx)+upright[3*(sy*UW+sx1)+k]*dx;
                unsigned b=upright[3*(sy1*UW+sx)+k]*(256-dx)+upright[3*(sy1*UW+sx1)+k]*dx;
                out[3*((unsigned)y*width+(unsigned)x)+k]=(unsigned char)((a*(256-dy)+b*dy+32768)/65536);
            }
        }
}
/* A sharp, screen-proportioned grid thumbnail from the first non-dark frame,
 * decoded with the same GIF decoder as the full preview. */
static int thumbnail(const char *path,const char *dest) {
    unsigned n=0,total=0;
    unsigned char *data=load(path,MAX_FILE,&n),*pixels=0,*upright=0,*thumb=0;
    struct decoder dec={0};
    int ms=0,ok=0,elapsed=0;
    mkdir(TMP,0700);
    unlink(dest);
    if (!data||!decoder_open(&dec,data,n)) goto done;
    upright=malloc(UW*UH*3); thumb=malloc(114*98*3);
    if (!upright||!thumb) goto done;
    for (int k=0;k<20&&next(&dec,&pixels,&ms)==1;++k) {
        fit(upright,pixels,dec.gif->w,dec.gif->h);
        resize_rgb(thumb,114,98,upright);
        unsigned lit=0;
        for (unsigned q=0;q<114u*98u;++q)
            if (thumb[q*3]>24||thumb[q*3+1]>24||thumb[q*3+2]>24) ++lit;
        ok=1; elapsed+=ms;
        if (lit>114u*98u/25||elapsed>=600) break;
    }
    if (ok) ok=jpeg(dest,thumb,114,98,&total);
done:
    if (!ok) unlink(dest);
    decoder_close(&dec); free(data); free(upright); free(thumb);
    return ok;
}
static int prepare(const char *path,int boot) {
    unsigned n=0,total=0;
    unsigned char *data=load(path,MAX_FILE,&n);
    struct decoder dec={0};
    int ok=0,count=0,r=0,ms=0;
    unsigned char *pixels=0,*upright=0,*rotated=0,*preview=0;
    char name[512],cnt[4];
    mkdir(TMP,0700);
    if (!boot) { unlink(TMP "/count"); unlink(TMP "/source-path"); }
    for (int i=0;i<OUTPUT_FRAMES;++i) {
        framepath(name,sizeof name,TMP,boot?"boot":"preview",i); unlink(name);
        if (!boot) { framepath(name,sizeof name,TMP,"boot",i); unlink(name); }
    }
    if (!data||!decoder_open(&dec,data,n)) goto done;
    upright=malloc(UW*UH*3);
    if (boot) rotated=malloc(UW*UH*3); else preview=malloc(PW*PH*3);
    if (!upright||(boot?!rotated:!preview)) goto done;
    int elapsed=0,tick=0;
    while (tick<3000&&(r=next(&dec,&pixels,&ms))==1) {
        elapsed+=ms;
        if (tick>=elapsed) continue;
        fit(upright,pixels,dec.gif->w,dec.gif->h);
        if (boot) {
            for (int y=0;y<UW;++y) for (int x=0;x<UH;++x)
                memcpy(rotated+3*(y*UH+x),upright+3*((UH-1-x)*UW+y),3);
        } else resize_rgb(preview,PW,PH,upright);
        while (tick<elapsed&&tick<3000) {
            framepath(name,sizeof name,TMP,boot?"boot":"preview",count);
            if (!jpeg(name,boot?rotated:preview,boot?UH:PW,boot?UW:PH,&total)) goto done;
            ++count; tick+=FRAME_MS;
        }
    }
    if (r<0||count<2) goto done;
    snprintf(cnt,sizeof cnt,"%02d",count);
    ok=boot ? count : (save(TMP "/source-path",path,(unsigned)strlen(path),0)&&save(TMP "/count",cnt,2,0));
done:
    decoder_close(&dec); free(data); free(upright); free(rotated); free(preview);
    return ok;
}
static int marker(const char *s,unsigned n) {
    if (!save(CHOICE ".tmp",s,n,1)) { unlink(CHOICE ".tmp"); return 0; }
    if (rename(CHOICE ".tmp",CHOICE)) { unlink(CHOICE ".tmp"); return 0; }
    sync(); return 1;
}
static int choose(const char *path) {
    unsigned n=0,total=0;
    unsigned char *b=load(TMP "/source-path",600,&n);
    int match=b&&n==strlen(path)&&!memcmp(b,path,n);
    free(b);
    if (!match) return 0;
    b=load(TMP "/count",2,&n);
    if (!b||n!=2||b[0]<'0'||b[0]>'7'||b[1]<'0'||b[1]>'9') { free(b); return 0; }
    int count=10*(b[0]-'0')+b[1]-'0'; free(b);
    if (count<2||count>OUTPUT_FRAMES) return 0;
    if (prepare(path,1)!=count) return 0;
    b=load(CHOICE,600,&n);
    char slot=b&&b[0]=='a'?'b':'a'; free(b);
    char dir[]=Q2_ANIM_DATA "/startup-a",src[512],dst[512],choice[600];
    dir[sizeof dir-2]=slot;
    mkdir(dir,0700);
    for (int i=0;i<75;++i) {
        framepath(dst,sizeof dst,dir,"boot",i); unlink(dst);
        if (i>=count) continue;
        framepath(src,sizeof src,TMP,"boot",i);
        b=load(src,MAX_FILE,&n);
        total+=n;
        int ok=b&&n>=4&&b[0]==255&&b[1]==216&&total<=MAX_OUTPUT&&save(dst,b,n,1);
        free(b);
        if (!ok) return 0;
    }
    snprintf(dst,sizeof dst,"%s/fps",dir);
    if (!save(dst,"10\n",3,1)) return 0;
    sync();
    int len=snprintf(choice,sizeof choice,"%c\n%s",slot,path);
    return len>2&&len<(int)sizeof choice&&marker(choice,(unsigned)len);
}
int main(int argc,char **argv) {
    if (argc==4&&!strcmp(argv[1],"--thumbnail")) return !thumbnail(argv[2],argv[3]);
    if (argc==3&&!strcmp(argv[1],"--preview")) return !prepare(argv[2],0);
    if (argc==3&&!strcmp(argv[1],"--select")) return !choose(argv[2]);
    if (argc==2&&!strcmp(argv[1],"--default")) return !marker("default\n",8);
    return 2;
}
