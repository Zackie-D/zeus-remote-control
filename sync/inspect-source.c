#include <fcntl.h>
#include <stdio.h>
#include <stdlib.h>
#include <unistd.h>
#include <string.h>
#include <sys/stat.h>
/* Inspect only metadata and the file type marker. Never transform protected content. */
int main(void){
    char *path=NULL;
    size_t size=0;
    ssize_t count;
    struct stat st;
    while ((count=getdelim(&path,&size,0,stdin))>0) {
        int fd=open(path,O_RDONLY|O_NOFOLLOW|O_NONBLOCK);
        char magic[5];
        ssize_t n=fd>=0?read(fd,magic,sizeof(magic)):-1;
        if(n<0 || fstat(fd,&st)!=0 || !S_ISREG(st.st_mode)) puts("error");
        else if(n==5 && !memcmp(magic,"%TSD-",5)) puts("protected");
        else printf("%lld\n",(long long)st.st_size);
        if(fd>=0) close(fd);
    }
    free(path);
    return ferror(stdin)?1:0;
}
