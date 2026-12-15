using WebApi.ShiftSwaps;

namespace WebApi.Infrastructure;

public sealed class EmployeeSwapOverdueHostedService(
    IServiceScopeFactory scopeFactory,
    TimeProvider timeProvider,
    ILogger<EmployeeSwapOverdueHostedService> logger) : BackgroundService
{
    public override async Task StartAsync(CancellationToken cancellationToken)
    {
        // Complete the first rollout before opening the API to writes.
        await using var scope = scopeFactory.CreateAsyncScope();
        await scope.ServiceProvider.GetRequiredService<EmployeeSwapOverdueLifecycle>().InitializeAsync(cancellationToken);
        await base.StartAsync(cancellationToken);
    }

    protected override async Task ExecuteAsync(CancellationToken stoppingToken)
    {
        using var timer = new PeriodicTimer(TimeSpan.FromMinutes(5), timeProvider);
        do
        {
            try
            {
                await using var scope = scopeFactory.CreateAsyncScope();
                await scope.ServiceProvider.GetRequiredService<EmployeeSwapOverdueLifecycle>().ScanAsync(stoppingToken);
            }
            catch (OperationCanceledException) when (stoppingToken.IsCancellationRequested) { return; }
            catch (Exception exception)
            {
                logger.LogError(exception, "Employee swap overdue scan failed; the next scheduled run will retry.");
            }
        } while (await timer.WaitForNextTickAsync(stoppingToken));
    }
}
