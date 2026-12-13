package src;

import java.awt.Desktop;
import java.net.URI;
import java.util.Arrays;
import src.manager.DownloadManager;
import src.web.Server;

public class Main {
    public static void main(String[] args) throws Exception {
        if (args.length == 3 && !args[0].startsWith("--")) {
            new DownloadManager(args[0],Integer.parseInt(args[1]),args[2]).startDownload();
            return;
        }
        String url = new Server().start();
        System.out.println("UniFetch is running at " + url);
        System.out.println("Keep this window open. Press Ctrl+C to stop the server.");
        if (Arrays.asList(args).contains("--open") && Desktop.isDesktopSupported()) {
            try { Desktop.getDesktop().browse(URI.create(url)); }
            catch (Exception e) { System.out.println("Open the address above in your browser."); }
        }
    }
}
