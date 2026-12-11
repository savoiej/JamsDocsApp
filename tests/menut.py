import os,asyncio,json,tempfile,threading,functools,http.server
# Admin console → Navigation menu: rearrange, rename, hide, add a header and a section, save, reload, reset
APP=os.path.join(os.path.dirname(os.path.abspath(__file__)),'..','web','jamsnet','index.html')
exec(open(os.path.join(os.path.dirname(os.path.abspath(__file__)),'harness.py')).read().split('async def main')[0])
SIDE="""[...document.querySelectorAll('#nav > *')].map(e=>e.classList.contains('navsec')?('['+e.querySelector('.navhd').textContent.trim()+': '+[...e.querySelectorAll('.navsub button')].map(b=>b.querySelector('.nvl').textContent).join(', ')+']'):e.classList.contains('navhdr')?('# '+e.textContent):e.classList.contains('nlhd')?'(networks)':e.matches('button')?e.querySelector('.nvl').textContent:'').filter(Boolean)"""
async def main():
    async with async_playwright() as p:
        b=await p.chromium.launch();pg=await b.new_page(viewport={'width':1400,'height':900})
        errs=[];pg.on('pageerror',lambda e:errs.append(str(e)))
        await pg.route(lambda u:u.startswith('https://'),lambda r:r.abort())
        TMP=tempfile.mkdtemp();html=open(APP).read().replace('<head>','<head><script>'+FAKE+'</script>',1)
        open(os.path.join(TMP,'index.html'),'w').write(html)
        await pg.route(lambda u:u.startswith('https://'),lambda r:r.abort())
        await pg.goto(f'http://127.0.0.1:{PORT}/index.html');await pg.wait_for_timeout(2500)
        await pg.evaluate("document.querySelector('[data-nlgo=admin]').click()");await pg.wait_for_timeout(1500)
        f=pg.frames[1]
        await f.click('[data-act=admTab][data-k=menu]');await pg.wait_for_timeout(300)
        # add header, rename, move Calendar into Sell, hide Accounting, rename Clients
        await f.click('[data-act=mnAdd][data-k=hdr]');await pg.wait_for_timeout(200)
        await pg.keyboard.type('Field ops')
        await f.click('[data-act=mnAdd][data-k=sec]');await pg.wait_for_timeout(200)
        await pg.keyboard.type('Favorites')
        cal=await f.evaluate("[...document.querySelectorAll('[data-mnl]')].find(i=>i.placeholder==='Calendar').dataset.mnl")
        sell=await f.evaluate("[...document.querySelectorAll('[data-mnt]')].find(i=>i.value==='Sell').dataset.mnt")
        await f.select_option(f'[data-mnmv="{cal}"]',sell);await pg.wait_for_timeout(200)
        acc=await f.evaluate("[...document.querySelectorAll('[data-mnl]')].find(i=>i.placeholder==='Accounting').dataset.mnl")
        await f.click(f'[data-act=mnHide][data-p="{acc}"]');await pg.wait_for_timeout(200)
        inp=await f.evaluate("[...document.querySelectorAll('[data-mnl]')].find(i=>i.placeholder==='Clients & invoices').dataset.mnl")
        await f.fill(f'[data-mnl="{inp}"]','Clients')
        # drag Dashboard (top) onto the Favorites section header
        favhd=await f.evaluate("[...document.querySelectorAll('[data-mnt]')].find(i=>i.value==='Sell').closest('[data-mnp]').dataset.mnp")
        dash=await f.evaluate("[...document.querySelectorAll('[data-mnl]')].find(i=>i.placeholder==='Dashboard').dataset.mnl")
        print('drag',dash,'->',favhd);await f.drag_and_drop(f'[data-mng="{dash}"]',f'[data-mnp="{favhd}"]');await pg.wait_for_timeout(300)
        print('after drag',await f.evaluate("S.ui.mnu.groups.map(g=>g.t==='sec'?g.title+'('+g.items.length+')':g.k||g.t+':'+(g.title||''))"))
        # move the Field ops header up 3
        for _ in range(3):
            hp=await f.evaluate("[...document.querySelectorAll('[data-mnt]')].find(i=>i.value==='Field ops').dataset.mnt")
            await f.click(f'[data-act=mnMove][data-p="g:{hp}"][data-d="-1"]');await pg.wait_for_timeout(100)
        print('before save sidebar unchanged:',(await pg.evaluate(SIDE))[:3])
        await f.click('[data-act=mnSave]');await pg.wait_for_timeout(1500)
        side=await pg.evaluate(SIDE);print('\n'.join(side))
        saved=await pg.evaluate("nlMenuGet()");print('saved',saved['saved'],'hidden',saved['menu']['hidden'])
        await pg.reload();await pg.wait_for_timeout(2500)
        side2=await pg.evaluate(SIDE);print('after reload same as saved:',side2==side)
        # reset
        await pg.evaluate("document.querySelector('[data-nlgo=admin]').click()");await pg.wait_for_timeout(1500)
        f=pg.frames[1];await f.click('[data-act=admTab][data-k=menu]');await pg.wait_for_timeout(300)
        await f.click('[data-act=mnReset]');await f.click('[data-act=mnSave]');await pg.wait_for_timeout(800)
        print('reset ->',(await pg.evaluate("nlMenuGet().saved"))==False,(await pg.evaluate(SIDE))[:4])
        print('ERR',errs[:5]);await b.close()
PORT=0
TMP_DIR=tempfile.mkdtemp()
tempfile.mkdtemp=lambda:TMP_DIR
class Q(http.server.SimpleHTTPRequestHandler):
    def log_message(self,*a):pass
srv=http.server.ThreadingHTTPServer(('127.0.0.1',0),functools.partial(Q,directory=TMP_DIR));PORT=srv.server_address[1];threading.Thread(target=srv.serve_forever,daemon=True).start()
asyncio.run(main())
