import base64
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/"resources"))
import driver
from install_remote import install

ALIAS="Lab-PC"
HOST_ID="abcdef012345"
class DriverTest(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home=Path(self.tmp.name)
        self.session=driver.Session(ALIAS,self.home/"config",HOST_ID)

    def test_invalid_host_rejected(self):
        for value in ("-oProxyCommand=bad","user@host","zeus-123\n","", "zeus-../escape"):
            with self.assertRaises(RuntimeError):driver.Session(value,"config",HOST_ID)

        for value in ("", "../escape", HOST_ID+"a", "Lab-PC"):
            with self.assertRaises(RuntimeError):driver.Session(ALIAS,"config",value)
        self.assertEqual(self.session.state,driver.Session("Renamed","config",HOST_ID).state)

    def test_remote_ssh_bootstrap_and_code_argv(self):
        cli=self.home/"Mock VS Code"
        cli.write_text("""#!/usr/bin/python3
import sys,json
from pathlib import Path
root=Path(__file__).parent
with (root/"args").open("a") as f:f.write(json.dumps(sys.argv[1:])+"\\n")
if "--install-extension" in sys.argv:(root/"ext").write_text(sys.argv[-1])
if "--list-extensions" in sys.argv and (root/"ext").exists(): print((root/"ext").read_text())
""")
        cli.chmod(0o700)
        self.session.code=cli
        with patch.object(self.session,"connect",return_value="/home/dev/zeus"):
            self.session.open_code("示例 project")
            self.session.open_code("/srv/extra")
            with self.assertRaises(RuntimeError):self.session.open_code("../outside")
        args=[json.loads(x) for x in (self.home/"args").read_text().splitlines()]
        self.assertEqual(sum('--install-extension' in x for x in args),1)
        self.assertIn(["--new-window","--remote","ssh-remote+"+ALIAS,"/home/dev/zeus/示例 project"],args)
        self.assertIn(["--new-window","--remote","ssh-remote+"+ALIAS,"/srv/extra"],args)

    def test_installer_only_in_owned_tree(self):
        data={'bin/demo':base64.b64encode(b'one').decode()}
        install(self.home,data)
        root=self.home/'.local/share/zeus-remote'
        file=root/'bin/demo'
        self.assertEqual(file.read_bytes(),b'one')
        self.assertEqual(file.stat().st_mode&0o777,0o700)
        timestamp=file.stat().st_mtime_ns
        install(self.home,data)
        self.assertEqual(timestamp,file.stat().st_mtime_ns)
        (root/'alias').symlink_to(self.home)
        for key in ('../a','alias/a','/tmp/file'):
            with self.assertRaises(ValueError):install(self.home,{key:'YQ=='})

    def test_ubuntu_install_is_repeatable(self):
        root=self.home/'.local/share/zeus-remote'
        install(self.home,{k.removeprefix('remote/'):base64.b64encode((ROOT/k).read_bytes()).decode() for k in (ROOT/'scripts/remote-files.txt').read_text().splitlines()})
        (self.home/'.oh-my-zsh').mkdir()
        (self.home/'.oh-my-zsh/oh-my-zsh.sh').touch()
        for cmd in ['systemctl','X0tigervnc']:
            stub=root/'bin'/cmd
            stub.write_text("#!/bin/sh\nexit 0\n")
            stub.chmod(0o700)
        env=dict(os.environ,HOME=str(self.home),PATH=str(root/'bin')+':/usr/bin:/bin')
        for _ in range(2):
            subprocess.run(['bash',str(root/'configure.sh'),'desktop'],env=env,check=True,stdout=subprocess.DEVNULL)
        self.assertTrue((self.home/'zeus').is_dir())
        services=self.home/'.config/systemd/user'
        self.assertEqual(set(x.name for x in services.iterdir()),set(driver.UNITS.values()))

    def test_ssh_is_noninteractive_on_refresh(self):
        with patch.object(driver.sp,'run',return_value=subprocess.CompletedProcess([],0,b'OK')) as run:
            self.session.run('true',quiet=True)
            args=run.call_args.args[0]
            self.assertEqual(args[:3],['/usr/bin/ssh','-F',str(self.home/'config')])
            self.assertIn('-oStrictHostKeyChecking=yes',args)
            self.assertIn('-oBatchMode=yes',args)
            self.assertEqual(args[-2:], [ALIAS,'true'])

    def test_branchless_terminal(self):
        with patch.object(driver.os,'execv',side_effect=SystemExit) as call:
            with self.assertRaises(SystemExit):self.session.terminal("shell","server")
            args=call.call_args.args[1]
            self.assertEqual(args[-3:-1],['-tt',ALIAS])
            self.assertIn('zeus-remote/bin/shell',args[-1])

    def test_tunnel_routes(self):
        with patch.object(self.session,'run',return_value='1017'),patch.object(driver.os,'execv',side_effect=SystemExit) as call:
            with self.assertRaises(SystemExit):self.session.tunnel("native")
            args=call.call_args.args[1]
            self.assertIn("127.0.0.1:15970:/run/user/1017/zeus-remote-gnome/rfb",args)
            self.assertIn("-oExitOnForwardFailure=yes",args)
            self.assertEqual(args[-2],ALIAS)
            self.assertNotIn("-p",args)


    def test_compression_only_for_selected_host_with_saved_flag(self):
        config=self.home/".ssh/config"
        state=self.home/"Library/Application Support/Zeus Remote/hosts"/HOST_ID
        state.mkdir(parents=True)
        with patch.object(Path,"home",return_value=self.home):
            self.assertNotIn("-oCompression=yes",driver.Session(ALIAS,config,HOST_ID).base)
            (state/"ssh-compression").write_text("1")
            self.assertIn("-oCompression=yes",driver.Session(ALIAS,config,HOST_ID).base)
            self.assertNotIn("-oCompression=yes",driver.Session("different",config,"123456789012").base)
            (state/"ssh-compression").write_text("0")
            self.assertNotIn("-oCompression=yes",driver.Session(ALIAS,config,HOST_ID).base)

if __name__=='__main__':unittest.main()
