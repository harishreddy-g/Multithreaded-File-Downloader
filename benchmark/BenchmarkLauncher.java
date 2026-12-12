import com.sun.management.OperatingSystemMXBean;
import java.lang.management.ManagementFactory;
import java.lang.management.ThreadInfo;
import java.lang.management.ThreadMXBean;
import java.util.Locale;
import src.manager.DownloadManager;

public final class BenchmarkLauncher {
    private static final class WorkerSampler extends Thread {
        private final ThreadMXBean threads = ManagementFactory.getThreadMXBean();
        private int peak;
        private long total;
        private long runnable;
        private long timedWaiting;

        WorkerSampler() {
            super("benchmark-sampler");
            setDaemon(true);
        }

        @Override
        public void run() {
            while (!isInterrupted()) {
                int live = 0;
                for (ThreadInfo info : threads.getThreadInfo(threads.getAllThreadIds())) {
                    if (info == null || !info.getThreadName().startsWith("Downloader-")) {
                        continue;
                    }
                    live++;
                    total++;
                    switch (info.getThreadState()) {
                        case RUNNABLE -> runnable++;
                        case TIMED_WAITING -> timedWaiting++;
                        default -> { }
                    }
                }
                peak = Math.max(peak, live);
                try {
                    Thread.sleep(500);
                } catch (InterruptedException finished) {
                    return;
                }
            }
        }
    }

    public static void main(String[] args) throws Exception {
        int workers = Integer.parseInt(args[1]);
        if (args.length == 5) {
            Thread other = new Thread(() -> new DownloadManager(args[3], workers, args[4]).startDownload());
            other.start();
            new DownloadManager(args[0], workers, args[2]).startDownload();
            other.join();
            return;
        }

        DownloadManager manager = new DownloadManager(args[0], workers, args[2]);
        OperatingSystemMXBean os = (OperatingSystemMXBean) ManagementFactory.getOperatingSystemMXBean();
        WorkerSampler sampler = new WorkerSampler();
        sampler.start();
        long cpuStart = os.getProcessCpuTime();
        long start = System.nanoTime();
        manager.startDownload();
        long elapsed = System.nanoTime() - start;
        long cpu = os.getProcessCpuTime() - cpuStart;
        sampler.interrupt();
        sampler.join();
        System.out.printf(Locale.ROOT, "BENCH %d %d %d %d %d %d%n",
                elapsed, cpu, sampler.peak, sampler.total, sampler.runnable, sampler.timedWaiting);
    }
}
