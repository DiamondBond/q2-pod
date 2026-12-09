/* Startup Screen: browse without committing, loop real decoded GIF frames,
 * explicitly select using the same check icons as the Lock Screen picker. */
#include "navigation.h"
#define DIR "/mnt/mmc/.q2/bootanimations"
#define CHOICE "/mnt/data/startup-choice"
#define TMP "/tmp/q2-startup-preview"
#define FILES 128
static struct {
    widget_t *page,*row,*image;
    char **files,**thumb_files,src[600];
    int thumb_n;
    int n,want,mode,count,frame,action;
    unsigned timer;
    unsigned long thread;
    volatile int busy,ok;
} su __attribute__((section(".scratch")));

static void show(void);
static void grid(void);
static int pick(void *,event_t *);
static int apply(void *,event_t *);
static void preview(void);
static int selected(int i) {
    unsigned n=0;
    unsigned char *b=read_all(CHOICE,600,&n);
    int ok=0;
    if (!i) ok=b?n==8&&!memcmp(b,"default\n",8):access("/release/assets/q2boot-000.jpg",0)!=0;
    else if (i<=su.n&&b&&n>2&&(b[0]=='a'||b[0]=='b')&&b[1]=='\n')
        ok=strlen(su.files[i-1])==n-2&&!memcmp(b+2,su.files[i-1],n-2);
    free(b); return ok;
}
static void su_text(void) {
    if (!su.row) return;
    unsigned n=0;
    unsigned char *b=read_all(CHOICE,600,&n);
    int custom=b?n>2&&(b[0]=='a'||b[0]=='b'):!access("/release/assets/q2boot-000.jpg",0);
    free(b);
    row_label(su.row,custom?"Startup Screen: Animation":"Startup Screen: Default");
}
static void drop(void) {
    for (int i=0;i<su.n;++i) free(su.files[i]);
    free(su.files); su.files=0; su.n=0;
}
static int by_path(const void *a,const void *b) {
    return strcmp(*(char *const *)a,*(char *const *)b);
}
static void frameurl(char *url,unsigned len,int i) {
    tk_snprintf(url,len,"file://" TMP "/preview-%03d.jpg",i);
}
static void clear_view(void) {
    stop_timer(&su.timer);
    su.image=0;
    widget_destroy_children(su.page);
    for (int i=0;i<30;++i) {
        char url[100]; frameurl(url,sizeof url,i);
        image_manager_unload_bitmap_by_name(image_manager(),url);
    }
}
static void thumbpath(char *path,unsigned n,int i) {
    tk_snprintf(path,n,TMP "/thumb-%03d.jpg",i);
}
static void thumburl(char *url,unsigned n,int i) {
    tk_snprintf(url,n,"file://" TMP "/thumb-%03d.jpg",i);
}
/* Same three-across, picture-only geometry as the Lock Screen picker.
 * The tile owns the click; the badge is purely visual, not another target. */
static void grid(void) {
    clear_view(); su.mode=0;
    widget_t *title=page_title(su.page,"Startup Screen",-1);
    int top=I(title,W_H);
    widget_t *view=scroll_view_create(su.page,0,top,375,client_h()-top);
    widget_set_prop_int(view,"yslidable",1);
    widget_set_prop_int(view,"xslidable",0);
    widget_set_prop_int(view,"virtual_h",((su.n+3)/3)*104);
    for (int k=0;k<=su.n;++k) {
        widget_t *tile=list_item_create(view,7+k%3*120,k/3*104,120,104);
        widget_use_style(tile,"s_listitem_black");
        widget_on(tile,EVT_CLICK,pick,(void *)(long)k);
        widget_t *img=image_create(tile,3,3,114,98);
        image_set_draw_type(img,IMAGE_DRAW_CENTER);
        widget_set_sensitive(img,0);
        if (!k) {
            widget_t *label=label_create(tile,3,3,114,98);
            widget_set_text_utf8(label,"Default");
            widget_set_sensitive(label,0);
        } else {
            char path[100],url[112];
            thumbpath(path,sizeof path,k-1);
            if (!access(path,0)) {
                thumburl(url,sizeof url,k-1);
                image_base_set_image(img,url);
            }
        }
        widget_t *badge=image_create(tile,12,12,28,28);
        widget_set_name(badge,"img_choice");
        image_set_draw_type(badge,IMAGE_DRAW_SCALE_DOWN);
        image_base_set_image(badge,selected(k)?"select":"unselect");
        widget_set_sensitive(badge,0);
    }
    page_push(view,1);
    su_text();
}
static void *thumb_job(void *unused) {
    for (int k=0;k<su.thumb_n;++k) {
        char path[100];
        thumbpath(path,sizeof path,k);
        int pid=fork(),status;
        if (!pid) {
            child_oom_first();
            execl("/usr/bin/q2animprep","q2animprep","--thumbnail",su.thumb_files[k],path,(char *)0);
            child_exit(127);
        }
        if (pid>0) waitpid(pid,&status,0);
        free(su.thumb_files[k]);
    }
    free(su.thumb_files); su.thumb_files=0; su.thumb_n=0;
    su.busy=0;
    return 0;
}
static int thumbs_done(const void *unused) {
    if (su.busy) return 8;
    su.timer=0;
    if (su.page) grid();
    return 0;
}
static void show(void) {
    clear_view(); drop(); su.mode=0;
    for (int k=0;k<FILES;++k) {
        char path[100],url[112];
        thumbpath(path,sizeof path,k); unlink(path);
        thumburl(url,sizeof url,k);
        image_manager_unload_bitmap_by_name(image_manager(),url);
    }
    su.files=calloc(FILES,sizeof *su.files);
    void *d=su.files&&card_mounted()?opendir(DIR):0;
    for (struct dirent *e;d&&su.n<FILES&&(e=readdir(d));) {
        const char *ext=strrchr(e->d_name,'.');
        if (e->d_name[0]=='.'||!ext||strcasecmp(ext,".gif")||strrchr(e->d_name,'\n')) continue;
        char path[600];
        tk_snprintf(path,sizeof path,DIR "/%s",e->d_name);
        if ((su.files[su.n]=strdup(path))) ++su.n;
    }
    if (d) closedir(d);
    if (su.n) qsort(su.files,su.n,sizeof *su.files,by_path);
    if (su.n) {
        su.thumb_files=calloc((unsigned)su.n,sizeof *su.thumb_files);
        if (su.thumb_files) {
            for (int k=0;k<su.n;++k) {
                char *copy=strdup(su.files[k]);
                if (!copy) break;
                su.thumb_files[su.thumb_n++]=copy;
            }
            su.busy=1;
            if (pthread_create(&su.thread,0,thumb_job,0)) {
                for (int k=0;k<su.thumb_n;++k) free(su.thumb_files[k]);
                free(su.thumb_files); su.thumb_files=0; su.thumb_n=0; su.busy=0;
            } else pthread_detach(su.thread);
        }
    }
    if (su.busy) {
        widget_t *view=page_list(su.page,su.page,0,"Startup Screen",1,48);
        page_row_detail(view,0,"Loading thumbnails",0,0);
        rearm(&su.timer,thumbs_done,100);
    } else grid();
}
static int animate(const void *unused) {
    if (!su.page||!su.image||su.count<2) { su.timer=0; return 0; }
    char url[100];
    int old=su.frame;
    su.frame=(su.frame+1)%su.count;
    frameurl(url,sizeof url,su.frame);
    image_base_set_image(su.image,url);
    widget_invalidate_force(su.image,0);
    frameurl(url,sizeof url,old);
    image_manager_unload_bitmap_by_name(image_manager(),url);
    return 8;
}
static void preview(void) {
    clear_view(); su.mode=1; su.frame=0;
    const char *name=su.want?strrchr(su.files[su.want-1],'/')+1:"Default";
    widget_t *title=page_title(su.page,name,-1);
    int top=I(title,W_H);
    int ph=client_h()-top-78;
    if (ph>192) ph=192;
    if (ph<1) ph=1;
    int view_y=top+ph+4;
    widget_t *view=scroll_view_create(su.page,0,view_y,375,client_h()-view_y);
    widget_set_prop_int(view,"yslidable",1);
    widget_set_prop_int(view,"virtual_h",70);
    if (su.want&&su.count>1) {
        char url[100]; frameurl(url,sizeof url,0);
        int pw=224*ph/192;
        su.image=image_create(su.page,(375-pw)/2,top,pw,ph);
        image_set_draw_type(su.image,IMAGE_DRAW_SCALE_DOWN);
        image_base_set_image(su.image,url);
    } else {
        widget_t *label=label_create(su.page,0,top,375,ph);
        widget_set_text_utf8(label,su.want?"Preview unavailable":"Default startup logo");
    }
    widget_t *label=list_row(view,0,apply,0);
    widget_set_text_utf8(label,selected(su.want)?"Selected":"Apply");
    if (su.want&&su.count<2) widget_set_enable(P(label,W_PARENT),0);
    page_push(view,1);
    if (su.image) rearm(&su.timer,animate,100);
}
static void *job(void *unused) {
    int pid=fork(),status;
    if (!pid) {
        child_oom_first();
        if (su.action==0)
            execl("/usr/bin/q2animprep","q2animprep","--preview",su.src,(char *)0);
        else if (su.action==1)
            execl("/usr/bin/q2animprep","q2animprep","--select",su.src,(char *)0);
        else execl("/usr/bin/q2animprep","q2animprep","--default",(char *)0);
        child_exit(127);
    }
    su.ok=pid>0&&waitpid(pid,&status,0)==pid&&!status;
    su.busy=0;
    return 0;
}
static int poll(const void *unused) {
    if (su.busy) return 8;
    su.timer=0;
    if (!su.page) return 0;
    if (!su.action) {
        unsigned n=0; unsigned char *b=read_all(TMP "/count",2,&n);
        su.count=su.ok&&b&&n==2?10*(b[0]-'0')+b[1]-'0':0;
        free(b);
        if (su.count<2||su.count>30) su.count=0;
        preview();
        if (!su.count) toast("Could not preview GIF (1 MB, up to 90 frames)");
    } else {
        preview();
        toast(su.ok?"Startup screen saved":"Could not save startup screen");
        su_text();
    }
    return 0;
}
static int start_job(int action) {
    stop_timer(&su.timer); su.action=action; su.busy=1;
    if (pthread_create(&su.thread,0,job,0)) {
        su.busy=0; return 0;
    }
    pthread_detach(su.thread);
    clear_view();
    void *view=page_list(su.page,su.page,0,"Startup Screen",1,48);
    page_row_detail(view,0,action?"Saving animation":"Preparing preview",0,0);
    rearm(&su.timer,poll,100);
    return 1;
}
/* A click's widget is still on AWTK's event stack: rebuild only on the next timer pass. */
static int begin_preview(const void *unused) {
    su.timer=0;
    if (!su.page||su.busy) return 0;
    su.count=0;
    if (!su.want) preview();
    else if (su.want<=su.n) {
        tk_snprintf(su.src,sizeof su.src,"%s",su.files[su.want-1]);
        if (!start_job(0)) toast("Could not prepare preview");
    }
    return 0;
}
static int pick(void *ctx,event_t *event) {
    if (!su.busy) {
        su.want=(int)(long)ctx;
        rearm(&su.timer,begin_preview,1);
    }
    return 0;
}
static int begin_apply(const void *unused) {
    su.timer=0;
    if (!su.page||su.busy||selected(su.want)) return 0;
    if (su.want&&(su.count<2||!card_room("/mnt/data",12,0))) {
        toast("Animation unavailable or not enough space");
        if (su.image) rearm(&su.timer,animate,100);
        return 0;
    }
    if (!start_job(su.want?1:2)) {
        toast("Could not save startup screen");
        if (su.image) rearm(&su.timer,animate,100);
    }
    return 0;
}
static int apply(void *ctx,event_t *event) {
    if (!su.busy&&!selected(su.want)) rearm(&su.timer,begin_apply,1);
    return 0;
}
static int su_closed(void *ctx,event_t *event) {
    stop_timer(&su.timer); su.page=su.image=0; drop(); su_text(); return 0;
}
static int su_keyup(void *ctx,event_t *event) {
    if (I(event,EVENT_KEY)!=KEY_RETURN) return 0;
    if (!su.busy) {
        if (su.mode) grid(); else navigator_back();
    }
    return STOP;
}
static int su_open(void *ctx,event_t *event) {
    if (!su.page&&!su.busy&&(su.page=page_open("startup_page",su_closed,su_keyup))) show();
    return 0;
}
static int su_shown(void *ctx,event_t *event) { su_text(); return 0; }
static int su_row_gone(void *ctx,event_t *event) {
    if (ctx==su.row) su.row=0; return 0;
}
void startup_row(void *win,void *view) {
    if (!view) return;
    su.row=list_row(view,"system_display",su_open,0);
    widget_on(su.row,EVT_DESTROY,su_row_gone,su.row);
    su_text();
    widget_on(win,EVT_WINDOW_FOREGROUND,su_shown,0);
}
