/* Minimal libc declarations for the no-sysroot MIPS helper. */
#ifndef Q2_ANIM_COMPAT_H
#define Q2_ANIM_COMPAT_H
#include <stddef.h>
#include <stdint.h>
typedef void FILE;
void *malloc(size_t), *calloc(size_t,size_t), *realloc(void *,size_t);
void free(void *);
void *memcpy(void *,const void *,size_t), *memset(void *,int,size_t), *memmove(void *,const void *,size_t);
int memcmp(const void *,const void *,size_t), strcmp(const char *,const char *);
size_t strlen(const char *);
int abs(int);
FILE *fopen(const char *,const char *);
size_t fread(void *,size_t,size_t,FILE *), fwrite(const void *,size_t,size_t,FILE *);
int fclose(FILE *), ferror(FILE *), fflush(FILE *), fileno(FILE *);
int fsync(int), mkdir(const char *,unsigned), unlink(const char *), rename(const char *,const char *);
int snprintf(char *,size_t,const char *,...);
void sync(void);
#define assert(x) ((void)0)
static inline float floorf(float x) { int n=(int)x; return (float)(n-(x<(float)n)); }
#endif
