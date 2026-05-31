package src.task;

import java.net.URL;
import java.net.HttpURLConnection;
import java.io.File;
import java.io.InputStream;
import java.io.FileOutputStream;

public class DownloadTask implements Runnable {

        private static final String DOWNLOAD_DIR = "downloads";

        private String url;
        private long start;
        private long end;

        public DownloadTask(
                        String url,
                        long start,
                        long end) {

                this.url = url;
                this.start = start;
                this.end = end;
        }

        @Override
        public void run() {

                try {

                        System.out.println(

                                        Thread.currentThread().getName()

                                                        + " downloading bytes "

                                                        + start + " - " + end

                        );

                        File downloadDir = new File(DOWNLOAD_DIR);
                        if (!downloadDir.exists()) {
                            downloadDir.mkdirs();
                        }

                        URL fileUrl = new URL(url);

                        HttpURLConnection con = (HttpURLConnection) fileUrl.openConnection();

                        con.setRequestProperty(
                                        "Range",
                                        "bytes="
                                                        + start
                                                        + "-"
                                                        + end);

                        int responseCode = con.getResponseCode();

                        long fileSize = con.getContentLengthLong();

                        System.out.println(

                                        Thread.currentThread().getName()

                                                        + " Response Code: "

                                                        + responseCode

                        );

                        try (InputStream in = con.getInputStream();
                             FileOutputStream out = new FileOutputStream(

                                        DOWNLOAD_DIR + File.separator + "part_"

                                                        + start

                                                        + ".tmp")) {

                                byte[] buffer = new byte[4096];

                                int bytesRead;

                                long downloaded = 0;

                                int lastPercentage = 0;

                                while ((bytesRead = in.read(buffer)) != -1) {

                                        out.write(
                                                        buffer,
                                                        0,
                                                        bytesRead);

                                        downloaded += bytesRead;

                                        if (fileSize > 0) {

                                                int percentage = (int) ((downloaded * 100)
                                                                / fileSize);

                                                if (percentage % 25 == 0
                                                                &&
                                                                percentage != lastPercentage) {

                                                        System.out.println(

                                                                        Thread.currentThread()
                                                                                        .getName()

                                                                                        + " : "

                                                                                        + percentage

                                                                                        + "%"

                                                        );

                                                        lastPercentage = percentage;
                                                }
                                        }

                                        Thread.sleep(100);
                                }
                        }

                        System.out.println(

                                        Thread.currentThread().getName()

                                                        + " Download Complete"

                        );

                } catch (Exception e) {

                        System.out.println(

                                        Thread.currentThread().getName()

                                                        + " Error : "

                                                        + e.getMessage()

                        );
                }
        }
}