from hub.web import make_server
from test_hub import Fixture

class PortTests(Fixture):
    def test_restart_reuses_browser_origin_without_saving_token(self):
        server=make_server(self.hub)
        port=server.server_port
        token=server.token
        server.server_close()
        second=make_server(self.hub)
        self.addCleanup(second.server_close)
        self.assertEqual(second.server_port,port)
        self.assertNotEqual(second.token,token)
        data=(self.settings.path.parent/'web-port.json').read_text()
        self.assertNotIn(token,data)

    def test_occupied_port_falls_back_without_disrupting_other_panel(self):
        first=make_server(self.hub)
        self.addCleanup(first.server_close)
        second=make_server(self.hub)
        self.addCleanup(second.server_close)
        self.assertNotEqual(first.server_port,second.server_port)
