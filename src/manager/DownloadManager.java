package src.manager;

import java.io.File;
import java.io.FileInputStream;
import java.io.FileOutputStream;
import java.io.InputStream;
import java.net.HttpURLConnection;
import java.net.URL;

import src.task.DownloadTask;

public class DownloadManager {

    private static final String DOWNLOAD_DIR = "downloads";

    private String url;
    private long fileSize;
    private int numberOfThreads;
    private String outputFileName;

    public DownloadManager(
            String url,
            int numberOfThreads,
            String outputFileName) {

        this.url = url;
        this.numberOfThreads = numberOfThreads;
        this.outputFileName = outputFileName;
    }

    private long fetchFileSize() throws Exception {

        URL fileUrl = new URL(url);
        HttpURLConnection con = (HttpURLConnection) fileUrl.openConnection();
        con.setRequestMethod("HEAD");
        con.connect();

        long length = con.getContentLengthLong();
        con.disconnect();

        if (length <= 0) {
            con = (HttpURLConnection) fileUrl.openConnection();
            con.setRequestProperty("Range", "bytes=0-0");
            con.connect();

            int responseCode = con.getResponseCode();
            if (responseCode == HttpURLConnection.HTTP_PARTIAL
                    || responseCode == HttpURLConnection.HTTP_OK) {
                String contentRange = con.getHeaderField("Content-Range");
                if (contentRange != null && contentRange.contains("/")) {
                    length = Long.parseLong(
                            contentRange.substring(contentRange.lastIndexOf('/') + 1));
                } else {
                    length = con.getContentLengthLong();
                }
            }
            try (InputStream in = con.getInputStream()) {
                // consume the response if any
            }
            con.disconnect();
        }

        return length;
    }

    public void startDownload() {

        try {

            long startTime = System.currentTimeMillis();

            fileSize = fetchFileSize();

            if (fileSize <= 0) {
                throw new RuntimeException("Unable to determine file size for download.");
            }

            File downloadDir = new File(DOWNLOAD_DIR);
            if (!downloadDir.exists()) {
                downloadDir.mkdirs();
            }

            long chunkSize = fileSize / numberOfThreads;

            Thread[] threads = new Thread[numberOfThreads];

            for (int i = 0; i < numberOfThreads; i++) {

                long start = i * chunkSize;

                long end = (start + chunkSize) - 1;

                if (i == numberOfThreads - 1) {

                    end = fileSize - 1;
                }

                System.out.println(

                        "Thread "

                                + (i + 1)

                                + " -> "

                                + start

                                + " to "

                                + end

                );

                DownloadTask task = new DownloadTask(

                        url,

                        start,

                        end

                );

                Thread t = new Thread(

                        task,

                        "Downloader-"
                                + (i + 1)

                );

                threads[i] = t;

                t.start();
            }

            System.out.println(
                    "Main Thread Waiting...");

            for (int i = 0; i < numberOfThreads; i++) {

                threads[i].join();
            }

            System.out.println(
                    "\nAll downloads completed.");

            mergeFiles(chunkSize);

            long endTime = System.currentTimeMillis();

            long totalTime = endTime - startTime;

            double seconds = totalTime / 1000.0;

            double speed = (fileSize / 1024.0)
                    / seconds;

            System.out.println(
                    "\n===== DOWNLOAD STATS =====");

            System.out.println(
                    "File Size : "
                            + fileSize
                            + " bytes");

            System.out.println(
                    "Threads : "
                            + numberOfThreads);

            System.out.println(
                    "Time Taken : "
                            + seconds
                            + " sec");

            System.out.println(
                    "Average Speed : "
                            + speed
                            + " KB/s");

        } catch (Exception e) {

            System.out.println(
                    e.getMessage());
        }
    }

    private void mergeFiles(
            long chunkSize) {

        try {

            FileOutputStream mergedFile = new FileOutputStream(
                    DOWNLOAD_DIR + File.separator + outputFileName);

            byte[] buffer = new byte[4096];

            for (int i = 0; i < numberOfThreads; i++) {

                long start = i * chunkSize;

                String fileName =

                        "part_"

                                + start

                                + ".tmp";

                System.out.println(
                        "Merging "
                                + fileName);

                FileInputStream in = new FileInputStream(
                        DOWNLOAD_DIR + File.separator + fileName);

                int bytesRead;

                while ((bytesRead = in.read(buffer)) != -1) {

                    mergedFile.write(
                            buffer,
                            0,
                            bytesRead);
                }

                in.close();
            }

            mergedFile.close();

            System.out.println(
                    "\nMerge Complete!");

            System.out.println(
                    "Final File : " + DOWNLOAD_DIR + File.separator + outputFileName);

            deleteTempFiles(chunkSize);

        } catch (Exception e) {

            System.out.println(
                    e.getMessage());
        }
    }

    private void deleteTempFiles(long chunkSize) {

        for (int i = 0; i < numberOfThreads; i++) {

            long start =
                    i * chunkSize;

            String fileName =
                    "part_" + start + ".tmp";

            File file =
                    new File(DOWNLOAD_DIR + File.separator + fileName);

            if (file.exists()) {

                file.delete();

                System.out.println(
                        "Deleted : "
                                + fileName
                );
            }
        }
    }
}